"""
End-to-end tests for the WhatsApp Cloud cost controls (24h window, monthly
limits, duplicate-webhook protection, Meta billing status), structured
orders, and photo handling. No network: every Meta/LLM call is mocked.

Run from backend/:   python -m pytest tests -q
"""

import datetime
import importlib
import os
import sys
import tempfile
import types

import pytest

# Optional heavy deps (RAG / document parsing) aren't needed for these tests.
for name in ("chromadb", "openpyxl", "pdfplumber", "docx"):
    try:
        importlib.import_module(name)
    except ImportError:
        stub = types.ModuleType(name)
        stub.Document = object
        stub.HttpClient = object
        sys.modules[name] = stub

_tmpdir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmpdir}/test.db"
os.environ.setdefault("SECRET_KEY", "test-secret")

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main  # noqa: E402
from app.auth import create_access_token, hash_password  # noqa: E402
from app.bot_engine import BotResult  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Channel, Client, Conversation, Lead, Order, User, WhatsAppMessageLog  # noqa: E402
from app import whatsapp_policy  # noqa: E402

PHONE_NUMBER_ID = "111222333"
CUSTOMER = "9779800000001"
OWNER = "9779811111111"


@pytest.fixture()
def env(monkeypatch):
    db = SessionLocal()
    for model in (WhatsAppMessageLog, Order, Lead, main.Message, Conversation, User, Channel, Client):
        db.query(model).delete()
    db.commit()

    client = Client(name="Test Kurta Shop", wa_phone_number_id="pending-x", owner_notify_number=OWNER, business_context="Delivery Rs 100 in KTM.")
    db.add(client)
    db.commit()
    channel = Channel(client_id=client.id, type="whatsapp_cloud", external_id=PHONE_NUMBER_ID, access_token="tok")
    user = User(email="o@x.com", password_hash=hash_password("pw"), name="Owner", client_id=client.id)
    db.add_all([channel, user])
    db.commit()

    sent = {"text": [], "template": []}
    counter = {"n": 0}

    def fake_send(phone_number_id, token, to, text):
        counter["n"] += 1
        sent["text"].append((to, text))
        return f"wamid.out{counter['n']}"

    def fake_template(phone_number_id, token, to, name, lang="en", params=None):
        counter["n"] += 1
        sent["template"].append((to, name, params))
        return f"wamid.tpl{counter['n']}"

    monkeypatch.setattr(main, "send_whatsapp_cloud_message", fake_send)
    monkeypatch.setattr(main, "send_whatsapp_cloud_template", fake_template)

    bot = {"result": BotResult(reply_text="Hajur, Rs 1,500 ho. Kun size chahiyo?")}
    seen_text = []

    def fake_bot(client, history, text):
        seen_text.append(text)
        return bot["result"]

    monkeypatch.setattr(main, "get_bot_response", fake_bot)

    http = TestClient(main.app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    yield types.SimpleNamespace(db=db, client=client, channel=channel, http=http, headers=headers, sent=sent, bot=bot, seen_text=seen_text)
    db.close()


def _webhook(msg_id, body=None, sender=CUSTOMER, message=None, statuses=None):
    value = {"metadata": {"phone_number_id": PHONE_NUMBER_ID}, "contacts": [{"wa_id": sender, "profile": {"name": "Sita"}}]}
    if message is None and body is not None:
        message = {"id": msg_id, "from": sender, "type": "text", "text": {"body": body}}
    if message is not None:
        value["messages"] = [message]
    if statuses:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account", "entry": [{"id": "waba1", "changes": [{"field": "messages", "value": value}]}]}


def _conversation(env):
    env.db.expire_all()
    return env.db.query(Conversation).filter_by(customer_phone=CUSTOMER).first()


def test_customer_message_gets_reply_logged_as_service(env):
    r = env.http.post("/webhook/meta", json=_webhook("wamid.in1", "dai yo kurta kati ho?"))
    assert r.status_code == 200
    assert env.sent["text"] == [(CUSTOMER, "Hajur, Rs 1,500 ho. Kun size chahiyo?")]
    conv = _conversation(env)
    assert conv.last_customer_message_at is not None
    assert whatsapp_policy.monthly_usage(env.db, env.client)["service_sent"] == 1


def test_duplicate_webhook_is_answered_only_once(env):
    env.http.post("/webhook/meta", json=_webhook("wamid.dup", "price?"))
    env.http.post("/webhook/meta", json=_webhook("wamid.dup", "price?"))  # Meta retry
    assert len(env.sent["text"]) == 1


def test_monthly_service_limit_blocks_replies(env):
    env.client.wa_monthly_service_limit = 1
    env.db.commit()
    env.http.post("/webhook/meta", json=_webhook("wamid.a", "hi"))
    env.http.post("/webhook/meta", json=_webhook("wamid.b", "hello?"))
    assert len(env.sent["text"]) == 1  # second reply blocked by the cap


def test_unlimited_service_limit(env):
    env.client.wa_monthly_service_limit = -1
    env.db.commit()
    for i in range(3):
        env.http.post("/webhook/meta", json=_webhook(f"wamid.u{i}", "hi"))
    assert len(env.sent["text"]) == 3


def test_manual_reply_refused_after_24h_window(env):
    env.http.post("/webhook/meta", json=_webhook("wamid.w", "hi"))
    conv = _conversation(env)
    conv.last_customer_message_at = datetime.datetime.utcnow() - datetime.timedelta(hours=25)
    env.db.commit()
    r = env.http.post(f"/api/conversations/{conv.id}/reply", json={"text": "still there?"}, headers=env.headers)
    assert r.status_code == 409
    assert "template" in r.json()["detail"].lower()


def test_manual_reply_inside_window_is_sent_and_counted(env):
    env.http.post("/webhook/meta", json=_webhook("wamid.m", "hi"))
    conv = _conversation(env)
    r = env.http.post(f"/api/conversations/{conv.id}/reply", json={"text": "Namaste!"}, headers=env.headers)
    assert r.status_code == 200
    assert env.sent["text"][-1] == (CUSTOMER, "Namaste!")
    assert whatsapp_policy.monthly_usage(env.db, env.client)["service_sent"] == 2


def test_templates_off_by_default_then_capped(env):
    env.http.post("/webhook/meta", json=_webhook("wamid.t", "hi"))
    conv = _conversation(env)
    body = {"template_name": "order_dispatched", "params": ["Sita", "#12"]}
    r = env.http.post(f"/api/conversations/{conv.id}/template", json=body, headers=env.headers)
    assert r.status_code == 409  # default limit 0 = disabled

    env.client.wa_monthly_template_limit = 1
    env.db.commit()
    assert env.http.post(f"/api/conversations/{conv.id}/template", json=body, headers=env.headers).status_code == 200
    assert env.http.post(f"/api/conversations/{conv.id}/template", json=body, headers=env.headers).status_code == 409
    assert env.sent["template"] == [(CUSTOMER, "order_dispatched", ["Sita", "#12"])]


def test_meta_status_webhook_marks_billable(env):
    env.http.post("/webhook/meta", json=_webhook("wamid.s", "hi"))
    wamid = env.db.query(WhatsAppMessageLog).filter_by(direction="outbound").first().wamid
    status = {"id": wamid, "status": "delivered", "pricing": {"billable": True, "category": "service", "pricing_model": "PMP"}}
    env.http.post("/webhook/meta", json=_webhook(None, statuses=[status]))
    usage = env.http.get("/api/whatsapp/usage", headers=env.headers).json()
    assert usage["billable_reported_by_meta"] == 1
    assert usage["service_free_remaining"] == 999


def test_structured_order_saved_and_owner_alerted_by_template(env):
    env.client.wa_owner_alert_template = "new_order_alert"
    env.client.wa_monthly_template_limit = 10
    env.db.commit()
    env.bot["result"] = BotResult(
        reply_text="Order confirm bhayo! Dhanyabad.",
        order_summary="1 Kurta set (M, maroon) Rs 1500 + delivery Rs 100 = Rs 1600, COD",
        order_details={
            "order_summary": "1 Kurta set (M, maroon) Rs 1500 + delivery Rs 100 = Rs 1600, COD",
            "items": [{"name": "Kurta set", "variant": "M, maroon", "quantity": 1, "unit_price": 1500}],
            "customer_name": "Sita Sharma",
            "delivery_phone": "9800000001",
            "delivery_address": "Baneshwor, Kathmandu, near Everest Bank",
            "payment_method": "cod",
            "delivery_charge": 100,
            "total": 1600,
        },
    )
    env.http.post("/webhook/meta", json=_webhook("wamid.o", "ho confirm"))
    order = env.db.query(Order).first()
    assert order.total == 1600 and order.payment_method == "cod"
    assert order.delivery_address.startswith("Baneshwor")
    # Owner hasn't messaged the number in 24h -> free-form impossible -> template used
    assert env.sent["template"][0][0] == OWNER and env.sent["template"][0][1] == "new_order_alert"

    orders = env.http.get("/api/orders", headers=env.headers).json()
    assert orders[0]["items"][0]["variant"] == "M, maroon"


def test_owner_alert_free_form_when_owner_window_open(env):
    # Owner pings the business number -> owner's own 24h window opens; the
    # bot must not try to sell to the owner.
    env.http.post("/webhook/meta", json=_webhook("wamid.own", "hi", sender=OWNER))
    assert env.sent["text"] == []
    env.bot["result"] = BotResult(reply_text="Confirmed!", order_summary="2 tops Rs 2000", order_details={"order_summary": "2 tops Rs 2000", "items": [{"name": "Top", "quantity": 2}]})
    env.http.post("/webhook/meta", json=_webhook("wamid.o2", "yes confirm"))
    assert env.sent["text"][-1][0] == OWNER
    assert "New order" in env.sent["text"][-1][1]
    assert env.sent["template"] == []


def test_order_status_flow_and_refusal_warning(env):
    env.bot["result"] = BotResult(reply_text="Done", order_summary="1 bag Rs 900", order_details={"order_summary": "1 bag Rs 900", "items": [{"name": "Bag", "quantity": 1}]})
    env.http.post("/webhook/meta", json=_webhook("wamid.r1", "confirm"))
    order_id = env.db.query(Order).first().id
    assert env.http.patch(f"/api/orders/{order_id}", json={"status": "shipped"}, headers=env.headers).status_code == 400
    r = env.http.patch(f"/api/orders/{order_id}", json={"status": "refused"}, headers=env.headers)
    assert r.status_code == 200 and r.json()["customer_refusal_count"] == 1
    # Next order from the same customer carries the warning in the alert text
    env.http.post("/webhook/meta", json=_webhook("wamid.r2", "confirm again"))
    second = env.db.query(Order).order_by(Order.id.desc()).first()
    assert "refused/returned 1" in main._order_alert_text(env.db, second, "Sita")


def test_photo_is_described_and_passed_to_bot(env, monkeypatch):
    monkeypatch.setattr(main, "download_whatsapp_media", lambda media_id, token: (b"jpgbytes", "image/jpeg"))
    monkeypatch.setattr(main, "describe_image", lambda data, mime: "Maroon kurta set, text 'Rs 1500, code K-12'")
    message = {"id": "wamid.img", "from": CUSTOMER, "type": "image", "image": {"id": "media1", "mime_type": "image/jpeg", "caption": "yo XL ma cha?"}}
    env.http.post("/webhook/meta", json=_webhook(None, message=message))
    assert env.seen_text[-1].startswith("[Customer sent a photo: Maroon kurta set")
    assert env.seen_text[-1].endswith("yo XL ma cha?")


def test_unsupported_message_still_opens_window(env):
    sticker = {"id": "wamid.st", "from": CUSTOMER, "type": "sticker", "sticker": {"id": "s1"}}
    env.http.post("/webhook/meta", json=_webhook(None, message=sticker))
    assert _conversation(env).last_customer_message_at is not None
    assert env.sent["text"] == []


def test_gemini_args_to_plain():
    from app.bot_engine import TOOLS_GEMINI, _to_plain

    assert [f.name for f in TOOLS_GEMINI[0].function_declarations] == ["finalize_order", "cancel_order", "capture_lead", "request_human"]
    assert _to_plain({"items": ({"name": "Top"},)}) == {"items": [{"name": "Top"}]}


def test_messenger_text_and_photo_still_work(env, monkeypatch):
    page = Channel(client_id=env.client.id, type="messenger", external_id="PAGE1", access_token="ptok")
    env.db.add(page)
    env.db.commit()
    sent = []
    monkeypatch.setattr(main, "send_facebook_message", lambda tok, rid, text: sent.append((rid, text)))
    monkeypatch.setattr(main, "get_messenger_participant_name", lambda *a: "Ram")

    def evt(message):
        return {"object": "page", "entry": [{"id": "PAGE1", "messaging": [{"sender": {"id": "PSID1"}, "message": message}]}]}

    env.http.post("/webhook/meta", json=evt({"mid": "m1", "text": "kati ho?"}))
    assert sent == [("PSID1", "Hajur, Rs 1,500 ho. Kun size chahiyo?")]

    class FakeResp:
        content = b"img"
        headers = {"content-type": "image/jpeg"}
        def raise_for_status(self):
            pass

    monkeypatch.setattr(main.httpx, "get", lambda *a, **k: FakeResp())
    monkeypatch.setattr(main, "describe_image", lambda data, mime: "Black handbag")
    env.http.post("/webhook/meta", json=evt({"mid": "m2", "attachments": [{"type": "image", "payload": {"url": "https://cdn.example/x.jpg"}}]}))
    assert env.seen_text[-1] == "[Customer sent a photo: Black handbag]"
    assert len(sent) == 2
    conv = env.db.query(Conversation).filter_by(customer_phone="PSID1").first()
    assert conv.last_customer_message_at is not None


# --- Orders & Leads work queue ---------------------------------------------


def test_lead_captured_updated_not_duplicated_then_converted(env):
    env.bot["result"] = BotResult(reply_text="Hajur, team le call garcha.", lead={"interest": "50 kurtas wholesale", "contact_phone": "9800000009"})
    env.http.post("/webhook/meta", json=_webhook("wamid.l1", "50 ota chahiyo wholesale"))
    env.bot["result"] = BotResult(reply_text="Noted!", lead={"interest": "50 kurtas wholesale, maroon + black, by Friday"})
    env.http.post("/webhook/meta", json=_webhook("wamid.l2", "maroon ra black, friday samma"))

    leads = env.http.get("/api/leads", headers=env.headers).json()
    assert len(leads) == 1
    assert leads[0]["interest"].endswith("by Friday")
    assert leads[0]["contact_phone"] == "9800000009"  # kept from the first signal
    assert leads[0]["status"] == "new" and leads[0]["seen"] is False

    summary = env.http.get("/api/work-queue/summary", headers=env.headers).json()
    assert summary["new_leads"] == 1 and summary["open_leads"] == 1
    conv = env.http.get("/api/conversations", headers=env.headers).json()[0]
    assert conv["has_open_lead"] is True

    # Same chat orders -> lead converts automatically
    env.bot["result"] = BotResult(reply_text="Confirmed!", order_summary="50 kurtas", order_details={"order_summary": "50 kurtas", "items": [{"name": "Kurta", "quantity": 50}]})
    env.http.post("/webhook/meta", json=_webhook("wamid.l3", "confirm"))
    assert env.http.get("/api/leads", headers=env.headers).json()[0]["status"] == "converted"


def test_lead_status_notes_and_validation(env):
    env.bot["result"] = BotResult(reply_text="Ok", lead={"interest": "Notify when XL back"})
    env.http.post("/webhook/meta", json=_webhook("wamid.l4", "XL aayo bhane bhannus"))
    lead_id = env.http.get("/api/leads", headers=env.headers).json()[0]["id"]
    assert env.http.patch(f"/api/leads/{lead_id}", json={"status": "won"}, headers=env.headers).status_code == 400
    r = env.http.patch(f"/api/leads/{lead_id}", json={"status": "contacted", "notes": "Called, restock Monday"}, headers=env.headers)
    body = r.json()
    assert body["status"] == "contacted" and body["notes"] == "Called, restock Monday" and body["seen"] is True


def test_request_human_pauses_ai_and_flags_inbox(env):
    env.bot["result"] = BotResult(reply_text="Team member le chhitto reply garnuhuncha.", human_request="Complaint: wrong size delivered")
    env.http.post("/webhook/meta", json=_webhook("wamid.h1", "galat size aayo!"))
    conv = env.http.get("/api/conversations", headers=env.headers).json()[0]
    assert conv["assignee_type"] == "human"
    assert conv["attention_reason"] == "Complaint: wrong size delivered"
    assert env.http.get("/api/work-queue/summary", headers=env.headers).json()["needs_human"] == 1

    # AI stays quiet on the next customer message
    sent_before = len(env.sent["text"])
    env.http.post("/webhook/meta", json=_webhook("wamid.h2", "hello??"))
    assert len(env.sent["text"]) == sent_before

    # A human reply clears the reason
    env.http.post(f"/api/conversations/{conv['id']}/reply", json={"text": "Sorry! Exchange garidinchhu."}, headers=env.headers)
    assert env.http.get("/api/conversations", headers=env.headers).json()[0]["attention_reason"] is None


def test_new_orders_counted_until_seen(env):
    env.bot["result"] = BotResult(reply_text="Done", order_summary="1 bag Rs 900", order_details={"order_summary": "1 bag Rs 900", "items": [{"name": "Bag", "quantity": 1}], "total": 900})
    env.http.post("/webhook/meta", json=_webhook("wamid.n1", "confirm"))
    env.http.post("/webhook/meta", json=_webhook("wamid.n2", "one more"))
    summary = env.http.get("/api/work-queue/summary", headers=env.headers).json()
    assert summary["new_orders"] == 2 and summary["to_dispatch"] == 2
    assert env.http.get("/api/conversations", headers=env.headers).json()[0]["open_order_count"] == 2

    first_id = env.http.get("/api/orders", headers=env.headers).json()[-1]["id"]
    env.http.patch(f"/api/orders/{first_id}", json={"status": "delivered"}, headers=env.headers)  # acting marks it seen
    summary = env.http.get("/api/work-queue/summary", headers=env.headers).json()
    assert summary["new_orders"] == 1
    assert summary["delivered_this_month"] == 1 and summary["delivered_value_this_month"] == 900

    assert env.http.post("/api/work-queue/mark-seen", json={"kind": "orders"}, headers=env.headers).json()["updated"] == 1
    assert env.http.get("/api/work-queue/summary", headers=env.headers).json()["new_orders"] == 0
    assert env.http.post("/api/work-queue/mark-seen", json={"kind": "nope"}, headers=env.headers).status_code == 400


def test_bot_result_tool_parsing():
    r = BotResult(reply_text="")
    r.apply_tool_call("capture_lead", {"interest": "bulk"})
    r.apply_tool_call("request_human", {"reason": ""})
    assert r.lead == {"interest": "bulk"}
    assert r.human_request == "Customer asked for a person"
    assert r.has_action
