from django.contrib.auth.models import User
from django.test import TestCase

from accounts.models import Customer
from draws.models import Announcement, Notification


class SaveAndSendTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser("boss", password="x"))
        self.people = [Customer.objects.create(telegram_id=700 + i, name=f"P{i}", phone=f"+25190000010{i}") for i in range(2)]

    def post(self, **extra):
        return self.client.post("/admin/draws/announcement/add/", {
            "text_en": "Hello", "button": "none", "audience": "all", "title_en": "", "title_am": "", "text_am": "",
            "button_label_en": "", "button_label_am": "", "button_url": "", **extra})

    def test_edit_page_shows_the_send_button_for_a_draft(self):
        a = Announcement.objects.create(text_en="x")
        self.assertContains(self.client.get(f"/admin/draws/announcement/{a.pk}/change/"), "Save and SEND now")

    def test_save_and_send_queues_messages(self):
        r = self.post(_send="Save and SEND now")
        self.assertEqual(r.status_code, 302)
        a = Announcement.objects.get()
        self.assertTrue(a.is_sent)
        self.assertEqual(Notification.objects.filter(kind="announcement").count(), 2)

    def test_plain_save_does_not_send(self):
        self.post(_save="Save")
        self.assertFalse(Announcement.objects.get().is_sent)
        self.assertEqual(Notification.objects.count(), 0)

    def test_selected_with_nobody_stays_a_draft(self):
        self.post(_send="x", audience="selected")
        self.assertFalse(Announcement.objects.get().is_sent)
