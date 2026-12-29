import asyncio, datetime as dt, sys, uuid
import pytest


@pytest.fixture(scope="module", autouse=True)
def temp_storage(tmp_path_factory):
    """Loyihadagi haqiqiy bazaga tegmaslik uchun vaqtinchalik papka."""
    import backend.config as cfg
    tmp = tmp_path_factory.mktemp("stage1")
    cfg.STORAGE_DIR = tmp; cfg.DB_FILE = tmp / "t.db"
    cfg.DATABASE_URL = f"sqlite+aiosqlite:///{cfg.DB_FILE}"; cfg.SYNC_DATABASE_URL = f"sqlite:///{cfg.DB_FILE}"
    for m in [m for m in list(sys.modules) if m.startswith("backend") and m != "backend.config"]:
        del sys.modules[m]
    global init_db, get_db_context, User, DubJob, q
    from backend.db import init_db, get_db_context
    from backend.models import User, DubJob
    from backend.pipeline import quota as q


def _job(uid):
    return DubJob(id=uuid.uuid4().hex, user_id=uid, youtube_url="x", status="completed", created_at=q.utcnow())


def test_renewal_adds_videos():
    async def run():
        await init_db()
        async with get_db_context() as db:
            u = User(full_name="t", telegram_id=uuid.uuid4().int % 10**12); db.add(u); await db.commit(); await db.refresh(u)
            u = await q.activate_plan(db, u, "weekly")
            db.add_all([_job(u.id) for _ in range(7)]); await db.commit()
            first_end = u.plan_expires_at
            u = await q.activate_plan(db, u, "weekly")
            assert (await q.get_usage(db, u))["videos_remaining"] == 13
            assert u.plan_expires_at == first_end + dt.timedelta(days=7)
            db.add_all([_job(u.id) for _ in range(13)]); await db.commit()
            assert (await q.get_usage(db, u))["videos_remaining"] == 0
            u = await q.activate_plan(db, u, "weekly", days=7)
            assert (await q.get_usage(db, u))["videos_remaining"] == 10
            u = await q.activate_plan(db, u, "vip")          # boshqa tarifga o'tganda qoldiq saqlanadi
            assert (await q.get_usage(db, u))["videos_remaining"] == 80
    asyncio.run(run())


def test_one_video_one_key():
    from backend.yt import canonical_url, video_id
    from backend.pipeline.cache_manager import _get_cache_key as key
    a = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&index=2"
    assert canonical_url(a) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert key(a, "male") == key("https://youtu.be/dQw4w9WgXcQ?si=zz", "male")
    assert key("https://youtu.be/AAAAAAAAAAa", "male") != key("https://youtu.be/AAAAAAAAAAA", "male")
    assert video_id("salom") == ""


def test_sheet_rows_are_safe(monkeypatch):
    from backend import sheets
    monkeypatch.setenv("SHEETS_WEBHOOK_URL", "https://example.invalid")
    sheets._queue.clear()
    sheets.log("xabar", 1, "=HYPERLINK(1)", "/start login_abcDEF123")
    assert sheets._queue[0][2].startswith("'=") and "abcDEF" not in sheets._queue[0][5] and sheets._queue[0][4]
    sheets._queue.clear()


def test_admin_upload_then_lookup():
    from backend import tg_store, library
    async def run():
        await init_db()
        async with get_db_context() as db:
            await library.register_admin_item(db, "https://youtu.be/ZZZZZZZZZZ1", "male", "Dars", 60, "private", None, "FILE1")
        item = await tg_store.find("https://www.youtube.com/watch?v=ZZZZZZZZZZ1&list=x", "male")
        assert item.tg_file_id == "FILE1" and await tg_store.find("https://youtu.be/ZZZZZZZZZZ1", "female") is None
    asyncio.run(run())


def test_stored_video_is_sent_and_counted():
    from types import SimpleNamespace as NS
    from backend import telegram_bot as tb, library
    sent = []
    shown = []
    async def send_video(**kw): sent.append(kw)
    async def send_message(*a, **k): shown.append(a[1])
    async def edit_text(text, **k): shown.append(text)
    async def delete(): pass
    async def run():
        await init_db()
        async with get_db_context() as db:
            u = User(full_name="v", telegram_id=555); db.add(u); await db.commit(); await db.refresh(u)
            await library.register_admin_item(db, "https://youtu.be/YYYYYYYYYY1", "male", "Dars", 60, "private", None, "F2")
        msg = NS(bot=NS(send_video=send_video, send_message=send_message), chat=NS(id=555), edit_text=edit_text, delete=delete)
        tb.READY_STEP_SECONDS = 0
        tb._spawn = lambda coro: coro.close()
        assert await tb._deliver_cached(msg, u, "https://youtu.be/YYYYYYYYYY1", "male")
        async with get_db_context() as db:
            assert (await q.get_usage(db, u))["videos_remaining"] == 0   # bepul 1 ta video ayirildi
        assert sent[0]["video"] == "F2" and "caption" not in sent[0]
        assert len([t for t in shown if "/5]" in t]) == 5 and not any("ayirildi" in t for t in shown) and 555 not in tb._busy_users
    asyncio.run(run())


def test_playlist_and_live_rejected():
    from backend.yt import unsupported
    assert unsupported("https://www.youtube.com/playlist?list=PL1") and unsupported("https://youtube.com/live/dQw4w9WgXcQ")
    assert not unsupported("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1")


def test_referral_videos_by_friend_plan():
    async def run():
        await init_db()
        async with get_db_context() as db:
            from backend.models import Payment
            inv = User(full_name="i", telegram_id=901); db.add(inv); await db.commit(); await db.refresh(inv)
            total = 0
            for n, (plan_key, reward) in enumerate([("weekly", 1), ("monthly", 3), ("vip", 5)]):
                fr = User(full_name="f", telegram_id=902 + n, referred_by=inv.id); db.add(fr); await db.commit(); await db.refresh(fr)
                db.add(Payment(id=uuid.uuid4().hex, user_id=fr.id, plan=plan_key, amount=1, status="paid")); await db.commit()
                fr = await q.activate_plan(db, fr, plan_key)
                got = await q.reward_referrer_on_payment(db, fr)
                total += reward
                assert got.bonus_videos == total and got.plan == "free"
    asyncio.run(run())


def test_download_retries_without_cookies(monkeypatch, tmp_path):
    from backend.pipeline import downloader as d
    monkeypatch.setenv("YTDLP_PROXY", "socks5h://127.0.0.1:1")
    monkeypatch.setattr(d, "RETRY_PAUSE_S", 0)
    seen = []
    def audio(url, job_dir, proxy="", cookies=True):
        seen.append((bool(proxy), cookies))
        if len(seen) < 3:
            raise RuntimeError("SSL: UNEXPECTED_EOF_WHILE_READING")
        return "ok"
    assert d._with_retries(audio, "u", tmp_path) == "ok" and seen == [(False, True), (True, True), (True, False)]
    seen.clear()
    def private(url, job_dir, **kw):
        seen.append(1)
        raise RuntimeError("Private video")
    with pytest.raises(RuntimeError):
        d._with_retries(private, "u", tmp_path)
    assert len(seen) == 1


def test_dashboard_stats():
    import asyncio, uuid
    from backend import sheets
    from backend.db import init_db, get_db_context
    from backend.models import User, Payment

    async def run():
        await init_db()
        before = await sheets.build_stats()
        async with get_db_context() as db:
            u = User(full_name="Dash", signup_source="ig")
            db.add(u)
            await db.flush()
            db.add(Payment(id=uuid.uuid4().hex, user_id=u.id, plan="weekly", amount=19900, status="paid"))
            await db.commit()
        return before, await sheets.build_stats()

    before, after = asyncio.run(run())
    i = 1 + sheets.STAT_KEYS.index("revenue")
    assert sum(r[i] for r in after["monthly"]) - sum(r[i] for r in before["monthly"]) == 19900
    assert sum(r[1] for r in after["daily"]) - sum(r[1] for r in before["daily"]) == 1
    assert any(r[1] == "ig" for r in after["sources"])
    assert "Dash" not in str(after)


def test_feed_has_full_user_history():
    import asyncio, types, uuid
    from openpyxl import load_workbook
    from backend import sheets, funnel
    from backend.db import init_db, get_db_context
    from backend.models import User, Payment, PartnerWaitlist

    async def run():
        await init_db()
        tg = 777000111
        async with get_db_context() as db:
            u = User(full_name="=HYPERLINK(1)", telegram_id=tg, quiz_goal="study")
            db.add(u)
            await db.flush()
            db.add(Payment(id=uuid.uuid4().hex, user_id=u.id, plan="weekly", amount=19900, status="review"))
            db.add(PartnerWaitlist(telegram_id=tg))
            await db.commit()
        sheets._record("tugma", types.SimpleNamespace(id=tg, full_name="x"), "q:g:study")
        path, _ = await funnel.build_feed_xlsx()
        return tg, path

    tg, path = asyncio.run(run())
    wb = load_workbook(path)
    ws = wb["Foydalanuvchilar"]
    head = [c.value for c in ws[1]]
    row = next(r for r in ws.iter_rows(min_row=2) if r[head.index("Telegram ID")].value == tg)
    get = lambda name: row[head.index(name)]
    assert get("Ism").data_type != "f"
    assert get("To'lovni boshlagan").value and not get("Birinchi to'lov tasdiqlangan").value
    assert get("Hamkorlikka yozilgan").value
    assert get("Tugma bosgan").value == 1 and "q:g:study" in get("Harakatlar tarixi").value
    assert any(r[3] == tg for r in wb["Harakatlar"].iter_rows(min_row=2, values_only=True))


def test_dashboard_user_table():
    import asyncio
    from backend import sheets
    from backend.db import init_db

    async def run():
        await init_db()
        return await sheets.user_table()

    rows = asyncio.run(run())
    assert "Telegram ID" in rows[0] and "Harakatlar tarixi" in rows[0]
    assert all(len(r) == len(rows[0]) for r in rows)


def test_length_limit_checked_before_download(monkeypatch):
    import asyncio
    import pytest
    import backend.service as svc
    from backend.models import User
    from backend.pipeline.quota import QuotaError

    started = []
    monkeypatch.setattr(svc, "get_youtube_duration", lambda u: 31 * 60)
    monkeypatch.setattr(svc, "download_youtube_audio", lambda *a: started.append("audio"))
    monkeypatch.setattr(svc, "download_youtube_video_stream", lambda *a: started.append("video"))

    async def prog(*a):
        pass

    with pytest.raises(QuotaError):
        asyncio.run(svc.execute_dubbing(job_id="limit-job", source="https://youtu.be/CCCCCCCCCCC", is_youtube=True,
                                        voice_gender="male", user=User(id=None, plan="free"), progress=prog))
    assert started == []


def test_share_and_free_renew(monkeypatch):
    import asyncio, datetime, types, uuid
    from backend import funnel, telegram_bot as tb
    from backend.db import init_db, get_db_context
    from backend.models import User, DubJob

    assert "<b>@" in tb.share_caption(7) and "start=ref_7" in tb.share_caption(7)
    assert tb._result_kb("x", False).inline_keyboard[-1][0].callback_data == "share"
    sent = []

    async def send_message(chat_id, text, **kw):
        sent.append(chat_id)

    monkeypatch.setattr(tb, "bot", types.SimpleNamespace(send_message=send_message))
    noon = datetime.datetime(2030, 1, 10, 7, 0)  # Toshkentda 12:00

    async def run():
        await init_db()
        async with get_db_context() as db:
            u = User(full_name="Renew", telegram_id=555000222)
            db.add(u)
            await db.flush()
            db.add(DubJob(id=uuid.uuid4().hex, user_id=u.id, youtube_url="u", status="completed",
                          created_at=noon - datetime.timedelta(days=8)))
            await db.commit()
        await funnel.free_renew_tick(noon)
        await funnel.free_renew_tick(noon + datetime.timedelta(hours=1))
        await funnel.free_renew_tick(noon + datetime.timedelta(hours=12))  # tunda yubormaydi

    asyncio.run(run())
    assert sent.count(555000222) == 1
