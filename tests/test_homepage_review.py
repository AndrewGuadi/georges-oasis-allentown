"""Homepage launch rules: shared offers, contact details and service boundaries."""
import unittest
import re
from copy import deepcopy
from datetime import datetime
from unittest.mock import patch
from georges_oasis import create_app
from georges_oasis.content import load_content, local_now, public_content, service_status
from georges_oasis.models import Inquiry, db
from georges_oasis.public.sitemap import PAGES


class HomepageReviewTest(unittest.TestCase):
    def test_santa_report_separates_tests_and_legacy_requests(self):
        from georges_oasis.public.routes import SANTA_DATE, SANTA_OCCASION
        breakfast = 'Breakfast with Santa & Mrs. Claus'
        with self.app.app_context():
            for ref, occasion, state, size in [
                ('GO-6B5DC9E8ECDB', breakfast, 'new', 10000),
                ('GO-9056E03B7B1E', SANTA_OCCASION, 'new', 3),
                ('one', SANTA_OCCASION, 'confirmed', 4),
                ('two', SANTA_OCCASION, 'cancelled', 2),
                ('three', breakfast, 'new', None),
                ('four', 'Birthday', 'new', 12),
            ]:
                db.session.add(Inquiry(reference=ref, submission_key=ref, name='Private Guest',
                    contact_method='phone', contact_detail='private', contact_normalized='private',
                    occasion=occasion, guest_count=size, preferred_date=SANTA_DATE,
                    date_flexibility='Preferred date', interests=[], source_route='/', staff_state=state))
            db.session.commit()
        result = self.app.test_cli_runner().invoke(args=['santa-report'])
        self.assertEqual(result.exit_code, 0, result.exception)
        self.assertIn('Saved: 5 | Tests excluded: 2', result.output)
        self.assertIn('confirmed: 1 requests, 4 known guests', result.output)
        self.assertIn('cancelled: 1 requests, 2 known guests', result.output)
        self.assertIn('new: 1 requests, 0 known guests, 1 missing', result.output)
        self.assertIn('Repeated active contacts to review: 1', result.output)
        self.assertNotIn('private', result.output.lower())

    def setUp(self):
        self.app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://'})
        with self.app.app_context():
            db.create_all()
            self.source = load_content()
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_christmas_homepage_uses_eastern_cutoffs(self):
        cases = [
            ('2026-12-04T04:59:59+00:00', False, False),
            ('2026-12-04T05:00:00+00:00', True, True),
            ('2026-12-19T18:00:00+00:00', True, True),
            ('2026-12-19T20:59:59+00:00', True, True),
            ('2026-12-19T21:00:00+00:00', True, False),
            ('2027-01-01T04:59:59+00:00', True, False),
            ('2027-01-01T05:00:00+00:00', False, False),
            ('2027-12-10T12:00:00+00:00', False, False),
        ]
        for instant, photos, event in cases:
            now = local_now(datetime.fromisoformat(instant))
            with self.subTest(instant=instant), patch('georges_oasis.public.routes.local_now', return_value=now):
                html = self.client.get('/').get_data(as_text=True)
                self.assertEqual('christmas-2026/booths.webp' in html, photos)
                self.assertEqual('christmas-2026.css' in html, photos)
                self.assertEqual('href="#christmas"' in html, event)
                self.assertEqual('lunch-with-santa.webp' in html, event)

    def test_santa_lunch_reservation_validates_arrival_and_notifies_staff(self):
        self.app.config["INQUIRY_RECIPIENT"] = "staff@example.test"
        now = local_now(datetime.fromisoformat("2026-12-10T18:00:00+00:00"))
        with (
            patch("georges_oasis.public.routes.local_now", return_value=now),
            patch("georges_oasis.inquiries.local_now", return_value=now),
            patch("georges_oasis.inquiries.send_staff_email") as send_email,
        ):
            html = self.client.get("/").get_data(as_text=True)
            self.assertIn("first five confirmed reservations", html)
            self.assertIn('min="13:00" max="15:59"', html)
            form = {
                key: re.search(rf'name="{key}" value="([^"]+)"', html).group(1)
                for key in ("csrf_token", "submission_token")
            }
            form.update(name="Test Guest", phone="6105550123", guest_count="3")
            for arrival in ("12:59", "16:00"):
                rejected = self.client.post("/", data=form | {"arrival_time": arrival})
                self.assertEqual(rejected.status_code, 400)
                self.assertIn("Choose an arrival time from 1 PM", rejected.get_data(as_text=True))
            send_email.assert_not_called()

            valid_form = form | {"arrival_time": "15:59"}
            submitted = self.client.post("/", data=valid_form)
            self.assertEqual(submitted.status_code, 303)
            self.assertEqual(self.client.post("/", data=valid_form).location, submitted.location)
            receipt = self.client.get(submitted.location).get_data(as_text=True)
            self.assertIn("We received your reservation request.", receipt)

            send_email.assert_called_once()
            subject, body = send_email.call_args.args
            self.assertIn("Lunch with Santa reservation request", subject)
            self.assertIn("Planned arrival: 3:59 PM Eastern", body)
            with self.app.app_context():
                reservation = db.session.execute(db.select(Inquiry)).scalar_one()
                self.assertEqual(reservation.guest_count, 3)
                self.assertEqual(reservation.phone, "6105550123")
                self.assertEqual(reservation.notification_state, "sent")

    def test_shared_offers_exclude_tuesday_and_unapproved_details(self):
        source = deepcopy(self.source)
        source['special_menus'] = []
        source['offers'] = [dict(id=str(day), title=f'Approved offer {day}', weekday=day,
            start_time='15:00', end_time='20:00', price=None, terms='Dine in only.',
            metadata={'status':'approved','source':'Test fixture','reviewed_at':'2026-10-16'}) for day in [1,2,3,4]]
        self.app.config['SITE_CONTENT'] = source
        for route in ['/', '/specials']:
            html = self.client.get(route).get_data(as_text=True)
            self.assertNotIn('Approved offer 1', html)
            self.assertNotIn('$0', html)
            for day in [2,3,4]:
                self.assertIn(f'Approved offer {day}', html)
            self.assertIn('Dine in only.', html)
        source['offers'][1]['metadata']['status'] = 'paused'
        source['offers'][2]['metadata']['valid_until'] = '2020-01-01'
        self.app.config['SITE_CONTENT'] = source
        for route in ['/', '/specials']:
            html = self.client.get(route).get_data(as_text=True)
            self.assertNotIn('Approved offer 2', html)
            self.assertNotIn('Approved offer 3', html)

    def test_draft_specials_are_not_claimed_absent(self):
        for menu in self.source['special_menus']:
            menu['metadata']['status'] = 'draft'
        self.app.config['SITE_CONTENT'] = self.source
        for route in ['/', '/specials']:
            html = self.client.get(route).get_data(as_text=True)
            self.assertNotIn('no current specials', html)
            self.assertNotIn('Conflicting source prices', html)
            self.assertNotIn('Burger Night', html)
            for day in ['Wednesday','Thursday','Friday']:
                self.assertIn(day, html)

    def test_homepage_special_follows_the_restaurants_day(self):
        cases = [
            ('2026-11-11T04:59:00+00:00', None, None),
            ('2026-11-11T05:00:00+00:00', 'wednesday', 'Burger Night'),
            ('2026-11-12T05:00:00+00:00', 'thursday', 'Half-Price Appetizers'),
            ('2026-11-13T05:00:00+00:00', 'friday', 'Crabcake Fridays'),
            ('2026-11-14T05:00:00+00:00', None, None),
        ]
        for timestamp, day, title in cases:
            with self.subTest(timestamp=timestamp):
                now = datetime.fromisoformat(timestamp)
                with patch('georges_oasis.public.routes.public_content', lambda: public_content(now=now)):
                    html = self.client.get('/').get_data(as_text=True)
                if day is None:
                    self.assertNotIn('id="today-special-dialog"', html)
                    continue
                dialog = html.split('id="today-special-dialog"', 1)[1].split('</dialog>', 1)[0]
                self.assertIn(f'id="today-special-title">{title}</h2>', dialog)
                self.assertIn(f'href="/specials#special-{day}"', dialog)
                self.assertIn('Today from 3 PM', dialog)

        for item in self.source['special_menus'][0]['items']:
            item['metadata']['status'] = 'draft'
        self.app.config['SITE_CONTENT'] = self.source
        wednesday = datetime.fromisoformat('2026-11-11T20:00:00+00:00')
        with patch('georges_oasis.public.routes.public_content', lambda: public_content(now=wednesday)):
            self.assertNotIn('id="today-special-dialog"', self.client.get('/').get_data(as_text=True))

    def test_contact_is_shared_and_preview_is_not_indexed(self):
        self.app.config['INQUIRY_RECIPIENT'] = 'restaurant@example.test'
        for route in ['/'] + [page['path'] for page in PAGES]:
            response = self.client.get(route)
            html = response.get_data(as_text=True)
            self.assertIn('mailto:georgesoasisrestaurant@gmail.com', html)
            self.assertEqual(set(re.findall(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', html)), {'georgesoasisrestaurant@gmail.com'})
            self.assertEqual(response.headers['X-Robots-Tag'], 'noindex, nofollow')
        self.assertIn('Disallow: /\n', self.client.get('/robots.txt').get_data(as_text=True))

    def test_restaurant_next_service_exceptions_and_unknown_golf(self):
        restaurant = next(s for s in self.source['services'] if s['key'] == 'restaurant')
        now = datetime.fromisoformat('2026-10-16T06:00:00-04:00')
        self.assertEqual(service_status(restaurant, now)['note'], 'Opens at 7 AM today.')
        restaurant['exceptions'] = {'2026-10-16': []}
        self.assertEqual(service_status(restaurant, now)['exception_note'], 'Closed today: special schedule.')
        golf = next(s for s in self.source['services'] if s['key'] == 'golf')
        self.assertEqual(service_status(golf, now)['state'], 'unknown')

    def test_restaurant_hours_and_weekend_kitchen_cutoff(self):
        restaurant = next(s for s in self.source['services'] if s['key'] == 'restaurant')
        self.assertNotIn('dinner', [service['key'] for service in self.source['services']])
        self.assertEqual(restaurant['weekly'], {
            '0': [['07:00', '15:00']],
            '1': [['07:00', '15:00']],
            '2': [['07:00', '19:30']],
            '3': [['07:00', '19:30']],
            '4': [['07:00', '20:00']],
            '5': [['08:00', '20:00']],
            '6': [],
        })
        before_tuesday_close = service_status(restaurant, datetime.fromisoformat('2026-12-15T14:59:00-05:00'))
        at_tuesday_close = service_status(restaurant, datetime.fromisoformat('2026-12-15T15:00:00-05:00'))
        self.assertEqual(before_tuesday_close['state'], 'open')
        self.assertEqual(before_tuesday_close['note'], 'Until 3:00 PM Eastern')
        self.assertEqual(at_tuesday_close['state'], 'closed')
        for date in ('2026-11-13', '2026-11-14'):
            with self.subTest(date=date):
                after_cutoff = datetime.fromisoformat(f'{date}T19:30:00-05:00')
                closing = datetime.fromisoformat(f'{date}T20:00:00-05:00')
                self.assertEqual(service_status(restaurant, after_cutoff)['state'], 'open')
                self.assertEqual(service_status(restaurant, closing)['state'], 'closed')
        for path, hours_markup in (('/', 'quick-hours-panel'), ('/visit', 'dining-hours-table'), ('/order', 'dining-hours-table')):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                hours = html.split(hours_markup, 1)[1]
                self.assertIn(restaurant['schedule_note'], hours)
                self.assertRegex(hours, r'Tuesday</(?:dt|th)>\s*<(?:dd|td)>7 AM–3 PM')
                self.assertNotIn('dinner-hours', html)
        menu = self.client.get('/food-and-ice-cream').get_data(as_text=True)
        self.assertNotIn('restaurant and dinner hours separately', menu)
