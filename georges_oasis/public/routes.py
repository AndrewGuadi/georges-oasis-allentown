from datetime import date, datetime, time, timedelta, timezone
from flask import current_app, abort, g, make_response, redirect, render_template, request, session, url_for
from . import public_bp
from .sitemap import PAGES, LEGACY
from ..content import LOCAL, local_now, public_content, clock_time, money
from ..inquiries import (
    INTERESTS, OCCASIONS, SANTA_ARRIVAL_END, SANTA_ARRIVAL_START, SANTA_OCCASION,
    form_values, new_submission_token, submit_inquiry,
)
from ..models import db, homepage_promotions, current_promotions, Inquiry

SANTA_DATE = date(2026, 12, 19)
SANTA_END = datetime.combine(SANTA_DATE, time.fromisoformat(SANTA_ARRIVAL_END), tzinfo=LOCAL)

public_bp.add_app_template_filter(money, 'money')
public_bp.add_app_template_filter(clock_time, 'clock_time')

@public_bp.context_processor
def site_context():
    return {"site_pages":PAGES,"current_year":datetime.now(timezone.utc).year,**public_content()}

@public_bp.route("/", methods=["GET", "POST"])
def home():
    now = local_now()
    christmas = datetime(2026, 12, 4, tzinfo=LOCAL) <= now < datetime(2027, 1, 1, tzinfo=LOCAL)
    santa = christmas and now < SANTA_END
    g.santa_inquiry = santa
    values, errors, status = {}, {}, 200
    if request.method == "POST":
        if not santa:
            abort(404)
        values = form_values()
        values.update(
            inquiry_type="event", occasion=SANTA_OCCASION, contact_method="phone",
            email="", preferred_date=SANTA_DATE.isoformat(), date_flexibility="Preferred date",
            interests=[], notes="", arrival_time=request.form.get("arrival_time", ""),
        )
        inquiry, errors, status = submit_inquiry(values, santa=True)
        if inquiry:
            return redirect(url_for('public.inquiry_received', reference=inquiry.reference), code=303)
    if santa:
        if not values.get("submission_token") or g.get("inquiry_form_result") == "session_expired":
            values["submission_token"] = new_submission_token()
    response = make_response(render_template(
        "public/homepage.html",
        christmas=christmas,
        santa_lunch=santa,
        santa_arrival_min=SANTA_ARRIVAL_START,
        santa_arrival_max=(SANTA_END - timedelta(minutes=1)).strftime("%H:%M"),
        santa_values=values, santa_errors=errors,
        **homepage_promotions(),
    ), status)
    response.headers['Cache-Control'] = 'no-store' if santa else 'no-cache'
    if status == 429:
        response.headers['Retry-After'] = '900'
    return response

def page_view(page):
    def view():
        if request.method == 'POST' and page['key'] == 'gatherings':
            request.max_content_length = 32 * 1024
        context = {"page":page}
        if page["key"] == "specials":
            context.update(current_promotions())
        if page["key"] == "gatherings":
            if request.method == 'GET':
                from ..services.abuse import take_limit
                if not take_limit('inquiry-forms', request.remote_addr or 'unknown', 60):
                    abort(429)
            occasion, interest = request.args.get("occasion"), request.args.get("interest")
            values = {
                "occasion": occasion if occasion in OCCASIONS else "",
                "interests": [interest] if interest in INTERESTS else [],
            }
            errors, status = {},200
            if request.method == "POST":
                values = form_values()
                inquiry,errors,status = submit_inquiry(values)
                if inquiry:
                    return redirect(url_for('public.inquiry_received',reference=inquiry.reference),code=303)
                g.setdefault("inquiry_form_result", {
                    400: "validation_error",
                    429: "rate_limited",
                    503: "temporarily_unavailable",
                }.get(status, "submission_error"))
                if 'form' in errors and 'expired' in errors['form']:
                    values['submission_token'] = new_submission_token()
            values.setdefault('submission_token',new_submission_token())
            context.update(values=values, errors=errors, occasions=OCCASIONS, interests=INTERESTS)
            response = make_response(render_template('public/gatherings.html',**context),status)
            response.headers['Cache-Control'] = 'no-store'
            if status == 429:
                response.headers['Retry-After'] = '900'
            return response
        if page['key'] in ('food', 'ice_cream'):
            from ..services.public_cache import menu_response
            response = menu_response(lambda: make_response(render_template(f"public/{page['key']}.html", **context)))
        else:
            response = make_response(render_template(f"public/{page['key']}.html", **context))
        response.headers['Cache-Control'] = 'no-cache'
        return response
    return view

for page in PAGES:
    public_bp.add_url_rule(page['path'],endpoint=page['key'],view_func=page_view(page),methods=['GET','POST'] if page['key']=='gatherings' else ['GET'])

@public_bp.get('/inquiry-received/<reference>')
def inquiry_received(reference):
    if reference not in session.get('inquiry_receipts',[]):
        abort(404)
    inquiry = db.session.scalar(db.select(Inquiry).filter_by(reference=reference))
    if inquiry is None:
        abort(404)
    pending = session.get("analytics_inquiry_receipts", [])
    if reference in pending:
        g.inquiry_form_result = "saved"
        session["analytics_inquiry_receipts"] = [item for item in pending if item != reference]
    response = make_response(render_template('public/inquiry_received.html',reference=reference, customer_notification_state=inquiry.customer_notification_state, santa=inquiry.occasion in (SANTA_OCCASION, "Breakfast with Santa & Mrs. Claus")))
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    response.headers['Cache-Control'] = 'no-store'
    return response

def legacy_view(endpoint):
    def view():
        target=url_for('public.'+endpoint)
        if request.query_string:
            target+='?'+request.query_string.decode('utf-8',errors='replace')
        return redirect(target,code=301)
    return view

for index,(path,endpoint) in enumerate(LEGACY.items()):
    public_bp.add_url_rule(path,endpoint=f'legacy_{index}',view_func=legacy_view(endpoint))

@public_bp.get('/sitemap.xml')
def sitemap_xml():
    response=make_response(render_template('public/sitemap.xml',pages=PAGES))
    response.headers['Content-Type']='application/xml'
    return response

@public_bp.get('/robots.txt')
def robots():
    if not current_app.config['PRODUCTION']:
        return 'User-agent: *\nDisallow: /\n', 200, {'Content-Type':'text/plain'}
    return 'User-agent: *\nDisallow: /admin\nDisallow: /inquiry-received/\nSitemap: '+url_for('public.sitemap_xml',_external=True)+'\n',200,{'Content-Type':'text/plain'}
