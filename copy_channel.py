"""نسخ كل بوستات SOURCE إلى DEST (الأقدم -> الأحدث) بـ Telethon.
- forward_messages(drop_author=True): نسخ على سيرفر تليجرام بدون تحميل/رفع.
- الألبوم لا ينقسم أبداً. بعد كل دفعة: مقارنة تلقائية (ترتيب/نص/ميديا/ألبوم).
- التقدم يُحفظ بعد كل دفعة ناجحة ومتحقق منها، ويكمل بعد أي إعادة تشغيل."""
import asyncio, json, os, random, sys, time
from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from telethon.tl.functions.messages import SendVoteRequest
from telethon.tl.types import MessageMediaDocument, MessageMediaPhoto, MessageMediaWebPage

# ===== الإعدادات (المستودع لازم يكون Private) =====
class C:
    API_ID = 35802930
    API_HASH = "0f8ab03707aad9bf50c1b5fa24196780"
    SESSION_STRING = "1BVtsOIEBu5Gon6AZnLe5EnB6pie2ozFNBKEGNib-nvtHimo8u32PRKXnLg0Z2xjKFzuCzZVjvMRyTn81votd2e0z1bAFbEO1iBCcmSmSVX2f2nmWfzMwrgY0cTS94z1VU-unEJDhfU6YkxT1BW0f24iA7F_zgDW-l_CTT7eL_I_dV2nwyufsL_6p6zBWManHJRavSHfNwK6Ygy0NjD67np3Q4AuXS8JV9DsWy41ojyYWyyKj9ME94vnMZfC52cgrrKZnv7rg5E2F1c5s2wVct3ioEWU5pTPyE8fkT1dlXCo8__N3AaYWHiSk1o6mr65jOZP8sV2iO066USl62hP4oLfW7OcyxX4="  # من make_session.py

    SOURCE = "conan1996conan1996"  # القناة اللي بنقرأ منها
    DEST = "ifcbknfszch"           # القناة اللي بننسخ لها

    BATCH_MIN, BATCH_MAX = 17, 20          # حجم الدفعة عشوائي بين الرقمين
    DELAY_MIN, DELAY_MAX = 8, 25           # ثواني انتظار عشوائي بين الدفعات
    PER_UNIT = True                        # تحويل كل بوست (أو ألبوم) لوحده مثل التحويل اليدوي
    UNIT_DELAY = (1.5, 4.0)                # ثواني عشوائية بين كل بوست والتالي داخل الدفعة
    LONG_PAUSE_EVERY = (25, 40)            # كل كم دفعة نعمل استراحة طويلة (عشوائي)
    LONG_PAUSE = (180, 420)                # مدة الاستراحة الطويلة بالثواني
    VERIFY_RETRIES = 2                     # كم مرة نعيد دفعة فشل التحقق منها
    QUIZ_MODE = "vote"                     # "vote": يجاوب الاختبار بحسابك ثم يحوّله | "skip": يتخطاه ويسجله
    STRICT_MEDIA_ID = True                 # مقارنة id الصورة/الملف بين الأصل والنسخة



class Fatal(Exception):
    """خطأ لا يصلح معه إعادة المحاولة."""


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------- حفظ التقدم في الرسائل المحفوظة (Saved Messages) بحسابك ----------
# لا يحتاج Volume: التقدم محفوظ عند تليجرام نفسه ويبقى بعد أي إعادة تشغيل/نشر.
TAG = f"COPYSTATE:{C.SOURCE}>{C.DEST}:"
STATE_MSG = None


async def load_state(client):
    global STATE_MSG
    async for m in client.iter_messages("me", search=TAG, limit=20):
        if (m.raw_text or "").startswith(TAG):
            STATE_MSG = m
            return json.loads(m.raw_text[len(TAG):])
    return None


async def save_state(client, st):
    global STATE_MSG
    text = TAG + json.dumps(st)
    if STATE_MSG is None:
        STATE_MSG = await client.send_message("me", text)
    else:
        try:
            STATE_MSG = await client.edit_message(STATE_MSG, text)
        except errors.MessageNotModifiedError:
            pass


# ---------- قراءة المصدر: وحدات (رسالة أو ألبوم كامل) ثم دفعات ----------
async def units(client, src, after):
    cur, gid = [], None
    async for m in client.iter_messages(src, reverse=True, min_id=after):
        if m.action:  # رسائل خدمية (تثبيت، تغيير اسم...) لا تُنسخ
            continue
        g = m.grouped_id
        if cur and (g is None or g != gid):
            yield cur; cur = []
        cur.append(m); gid = g
        if g is None:
            yield cur; cur = []
    if cur:
        yield cur


async def batches(client, src, after):
    target, batch = random.randint(C.BATCH_MIN, C.BATCH_MAX), []
    async for u in units(client, src, after):
        if batch and len(batch) + len(u) > target:  # لا نقسم ألبوم أبداً
            yield batch
            batch, target = [], random.randint(C.BATCH_MIN, C.BATCH_MAX)
        batch.extend(u)
    if batch:
        yield batch


# ---------- التحقق ----------
def media_key(m):
    md = m.media
    if md is None or isinstance(md, MessageMediaWebPage):
        return None
    if not C.STRICT_MEDIA_ID:
        return type(md).__name__
    if isinstance(md, MessageMediaPhoto) and md.photo:
        return ("photo", md.photo.id)
    if isinstance(md, MessageMediaDocument) and md.document:
        return ("doc", md.document.id, md.document.size)
    return type(md).__name__


def ents(m):
    return [(type(e).__name__, e.offset, e.length, getattr(e, "url", None)) for e in (m.entities or [])]


def verify(srcs, dsts):
    """يرجع قائمة أخطاء (فاضية = كل شيء مطابق)."""
    if len(srcs) != len(dsts):
        return [f"العدد مختلف: مصدر {len(srcs)} / وجهة {len(dsts)}"]
    errs = []
    for i, (s, d) in enumerate(zip(srcs, dsts)):
        tag = f"#{i + 1} (src {s.id} -> dst {d.id})"
        if i and d.id <= dsts[i - 1].id:
            errs.append(f"{tag} الترتيب غلط")
        if (s.raw_text or "") != (d.raw_text or ""):
            errs.append(f"{tag} النص/الكابشن مختلف")
        if ents(s) != ents(d):
            errs.append(f"{tag} التنسيق/الروابط مختلفة")
        if media_key(s) != media_key(d):
            errs.append(f"{tag} الميديا مختلفة")
        if d.fwd_from is not None:
            errs.append(f"{tag} ظاهر عليها اسم المصدر")
        if (s.grouped_id is None) != (d.grouped_id is None):
            errs.append(f"{tag} حالة الألبوم مختلفة")
        if i:
            same_s = s.grouped_id is not None and s.grouped_id == srcs[i - 1].grouped_id
            same_d = d.grouped_id is not None and d.grouped_id == dsts[i - 1].grouped_id
            if same_s != same_d:
                errs.append(f"{tag} تقسيم الألبوم مختلف")
    return errs


# ---------- النسخ ----------
async def read_dest(client, dst, after):
    return [m async for m in client.iter_messages(dst, reverse=True, min_id=after)]


async def forward(client, src, dst, ids):
    """True = تم الإرسال، False = الدفعة غير قابلة للتحويل (نتخطاها)."""
    while True:
        try:
            await client.forward_messages(dst, ids, src, drop_author=True)
            return True
        except errors.FloodWaitError as e:
            log(f"FloodWait: نوم {e.seconds + 5}s")
            await asyncio.sleep(e.seconds + 5)
        except errors.QuizAnswerMissingError:
            # تليجرام يمنع تحويل الاختبار (Quiz) بدون اسم المصدر قبل الإجابة عليه
            if C.QUIZ_MODE != "vote":
                log(f"اختبار (Quiz) في {ids} - تخطي حسب QUIZ_MODE")
                return False
            if not await vote_quizzes(client, src, ids):
                raise
        except errors.RPCError as e:
            msg = e.message or ""
            if "FORWARDS_RESTRICTED" in msg:
                raise Fatal("القناة المصدر عليها 'Restrict saving content'. عطّلها وأعد التشغيل.")
            if msg in ("MESSAGE_IDS_EMPTY", "MESSAGE_ID_INVALID"):
                return False
            raise


async def vote_quizzes(client, src, ids):
    """يجاوب (بالخيار الأول) أي Quiz في الرسائل حتى يسمح تليجرام بتحويله. True لو لقي واحد."""
    found = False
    for m in await client.get_messages(src, ids=ids):
        if m and m.poll and m.poll.poll.quiz:
            found = True
            try:
                await client(SendVoteRequest(peer=src, msg_id=m.id, options=[m.poll.poll.answers[0].option]))
                log(f"تمت الإجابة على اختبار id={m.id} للسماح بتحويله")
            except errors.RPCError as e:
                log(f"تعذر التصويت على {m.id}: {e.message}")
    return found


def chunks(msgs):
    """يقسّم الرسائل لوحدات: رسالة مفردة أو ألبوم كامل."""
    out = []
    for m in msgs:
        if out and m.grouped_id is not None and out[-1][-1].grouped_id == m.grouped_id:
            out[-1].append(m)
        else:
            out.append([m])
    return out


async def forward_all(client, src, dst, msgs):
    """يحوّل الرسائل (وحدة وحدة لو PER_UNIT) ويرجع اللي اتحول فعلاً من المصدر."""
    sent = []
    for ch in (chunks(msgs) if C.PER_UNIT else [msgs]):
        if await forward(client, src, dst, [m.id for m in ch]):
            sent += ch
        else:
            log(f"تخطي {ch[0].id}-{ch[-1].id} (غير قابلة للتحويل)")
            st_skipped.append([m.id for m in ch])
        if C.PER_UNIT:
            await asyncio.sleep(random.uniform(*C.UNIT_DELAY))
    return sent


st_skipped = []


async def commit(client, st, last_src, last_dst, n):
    st.update(last_src_id=last_src, last_dst_id=last_dst, inflight=None, copied=st["copied"] + n)
    await save_state(client, st)


async def copy_batch(client, src, dst, st, ids):
    # نعيد جلب الرسائل مباشرة قبل التحويل (لو انحذف شيء في الأثناء)
    fresh = [m for m in await client.get_messages(src, ids=ids) if m and not m.action]
    if not fresh:
        return await commit(client, st, ids[-1], st["last_dst_id"], 0)
    fids = [m.id for m in fresh]
    for attempt in range(1, C.VERIFY_RETRIES + 2):
        st["inflight"] = fids
        await save_state(client, st)  # نسجل النية قبل الإرسال لنتعافى لو انقطع التشغيل
        st_skipped.clear()
        done = await forward_all(client, src, dst, fresh)
        if st_skipped:
            st.setdefault("skipped", []).extend(st_skipped)
        if not done:
            return await commit(client, st, ids[-1], st["last_dst_id"], 0)
        sent = await read_dest(client, dst, st["last_dst_id"])
        errs = verify(done, sent)
        if not errs:
            return await commit(client, st, ids[-1], sent[-1].id, len(done))
        log(f"فشل التحقق (محاولة {attempt}):", *errs[:5], sep="\n  ")
        if sent:
            await client.delete_messages(dst, [m.id for m in sent])  # نمسح النسخة الخاطئة
        await asyncio.sleep(30)
    raise Fatal(f"فشل التحقق بشكل متكرر للدفعة {fids[0]}-{fids[-1]}. تم الإيقاف وما انحفظ شيء خاطئ.")


async def recover(client, src, dst, st):
    """لو انقطع التشغيل في نص دفعة: نتحقق مما وصل فعلاً، نكمل من بعده، ولا نمسح شيئاً لا نعرفه."""
    ids = st["inflight"]
    sent = await read_dest(client, dst, st["last_dst_id"])
    if sent:
        srcs = [m for m in await client.get_messages(src, ids=ids) if m and not m.action]
        k = len(sent)
        ok = k <= len(srcs) and not verify(srcs[:k], sent)
        if ok and k < len(srcs):  # لا نقطع ألبوم في النص
            a, b = srcs[k - 1], srcs[k]
            ok = not (a.grouped_id is not None and a.grouped_id == b.grouped_id)
        if ok:
            log(f"تعافي: وصل {k} من {len(srcs)} من الدفعة سليمة، نكمل من بعدها")
            return await commit(client, st, srcs[k - 1].id, sent[-1].id, k)
        log(f"تحذير: {k} رسالة في الوجهة لا تطابق الدفعة المتوقعة (رسائل يدوية؟). لم يتم مسح أي شيء.")
        st["last_dst_id"] = sent[-1].id
    st["inflight"] = None
    await save_state(client, st)


async def run(client):
    src = await client.get_entity(C.SOURCE)
    dst = await client.get_entity(C.DEST)
    st = await load_state(client)
    if st is None:
        top = await client.get_messages(dst, limit=1)
        st = {"last_src_id": 0, "last_dst_id": top[0].id if top else 0,
              "inflight": None, "copied": 0, "skipped": []}
        await save_state(client, st)
    if st["inflight"]:
        await recover(client, src, dst, st)

    total = (await client.get_messages(src, limit=0)).total
    log(f"البداية بعد id={st['last_src_id']} | منسوخ سابقاً {st['copied']} | إجمالي بالمصدر ≈ {total}")
    n, next_long = 0, random.randint(*C.LONG_PAUSE_EVERY)
    async for batch in batches(client, src, st["last_src_id"]):
        await copy_batch(client, src, dst, st, [m.id for m in batch])
        n += 1
        log(f"تم حتى id={st['last_src_id']} | المجموع {st['copied']}/{total}")
        if n >= next_long:  # استراحة طويلة عشوائية
            n, next_long = 0, random.randint(*C.LONG_PAUSE_EVERY)
            p = random.uniform(*C.LONG_PAUSE)
            log(f"استراحة طويلة {int(p)}s")
            await asyncio.sleep(p)
        else:
            await asyncio.sleep(random.uniform(C.DELAY_MIN, C.DELAY_MAX))
    log(f"انتهى. تم نسخ {st['copied']} رسالة. دفعات متخطاة: {st['skipped'] or 'لا يوجد'}")


async def main():
    if not C.SESSION_STRING:
        sys.exit("SESSION_STRING فاضي في أعلى copy_channel.py. شغّل make_session.py محلياً أولاً.")
    async with TelegramClient(StringSession(C.SESSION_STRING), C.API_ID, C.API_HASH) as client:
        last, same = None, 0
        for attempt in range(1, 21):  # أي انقطاع/خطأ مؤقت: نكمل من آخر نقطة محفوظة
            try:
                return await run(client)
            except Fatal as e:
                sys.exit(f"توقف: {e}")
            except (errors.AuthKeyError, errors.SessionRevokedError, errors.UnauthorizedError) as e:
                sys.exit(f"الجلسة غير صالحة ({e}). أعد make_session.py.")
            except Exception as e:
                key = f"{type(e).__name__}:{e}"
                same = same + 1 if key == last else 1
                last = key
                if same >= 4:  # نفس الخطأ يتكرر = لن يُحل بالانتظار، نوقف بدل ما نحرق الرصيد
                    sys.exit(f"توقف: نفس الخطأ تكرر {same} مرات: {key}")
                log(f"خطأ ({key}) - إعادة محاولة {attempt}/20 بعد 60s")
                await asyncio.sleep(60)
        sys.exit("فشلت المحاولات المتكررة.")


if __name__ == "__main__":
    asyncio.run(main())
