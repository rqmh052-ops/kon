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
    UNIT_DELAY = (1.5, 4.0)                # ثواني عشوائية بين كل بوست والتالي داخل الدفعة
    LONG_PAUSE_EVERY = (25, 40)            # كل كم دفعة نعمل استراحة طويلة (عشوائي)
    LONG_PAUSE = (180, 420)                # مدة الاستراحة الطويلة بالثواني
    VERIFY_RETRIES = 2                     # كم مرة نعيد دفعة فشل التحقق منها
    QUIZ_MODE = "vote"                     # "vote": يجاوب الاختبار بحسابك ثم يحوّله | "skip": يتخطاه ويسجله
    STRICT_MEDIA_ID = True                 # مقارنة id الصورة/الملف بين الأصل والنسخة
    ACCEPT_SOFT = True                     # اختلاف بسيط (نص/تنسيق/ميديا) مع وصول الرسالة: نقبلها ونسجل تنبيه
    MODE = "cleanup"                       # "cleanup": فحص/تنظيف التكرارات ثم يخرج | "copy": النسخ العادي
    CLEANUP_CONFIRM = -1                   # -1 = فحص فقط. لحذف التكرارات اكتب الرقم اللي طلعه الفحص



class Fatal(Exception):
    """خطأ لا يصلح معه إعادة المحاولة."""


def log(*a, sep=" "):
    print(time.strftime("%H:%M:%S"), sep.join(str(x) for x in a), flush=True)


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
    st["skipped"] = st.get("skipped", [])[-60:]  # حد رسالة تليجرام 4096 حرف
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


def kind(m):
    md = m.media
    if md is None or isinstance(md, MessageMediaWebPage):
        return None
    return type(md).__name__


def desc(m):
    """وصف قصير للرسالة للّوج (يساعد نعرف أي نوع رسالة يسبب مشكلة)."""
    md = m.media
    k = type(md).__name__ if md is not None else "نص"
    poll = getattr(m, "poll", None)
    if poll is not None and getattr(poll.poll, "quiz", False):
        k += "(quiz)"
    return f"id={m.id} {k}"


def ents(m):
    return [(type(e).__name__, e.offset, e.length, getattr(e, "url", None)) for e in (m.entities or [])]


def verify(srcs, dsts):
    """يرجع (hard, soft): hard = أخطاء حقيقية، soft = اختلافات بسيطة (الرسالة وصلت)."""
    if len(srcs) != len(dsts):
        return [f"العدد مختلف: مصدر {len(srcs)} / وجهة {len(dsts)} | المصدر: "
                + ", ".join(desc(s) for s in srcs[:8])], []
    hard, soft = [], []
    for i, (s, d) in enumerate(zip(srcs, dsts)):
        tag = f"#{i + 1} ({desc(s)} -> dst {d.id})"
        if i and d.id <= dsts[i - 1].id:
            hard.append(f"{tag} الترتيب غلط")
        if d.fwd_from is not None:
            hard.append(f"{tag} ظاهر عليها اسم المصدر")
        if (s.grouped_id is None) != (d.grouped_id is None):
            hard.append(f"{tag} حالة الألبوم مختلفة")
        if i:
            same_s = s.grouped_id is not None and s.grouped_id == srcs[i - 1].grouped_id
            same_d = d.grouped_id is not None and d.grouped_id == dsts[i - 1].grouped_id
            if same_s != same_d:
                hard.append(f"{tag} تقسيم الألبوم مختلف")
        if (s.raw_text or "") != (d.raw_text or ""):
            soft.append(f"{tag} النص/الكابشن مختلف")
        if ents(s) != ents(d):
            soft.append(f"{tag} التنسيق/الروابط مختلفة")
        if media_key(s) != media_key(d):
            soft.append(f"{tag} الميديا مختلفة")
    if soft and not C.ACCEPT_SOFT:
        hard, soft = hard + soft, []
    return hard, soft


# ---------- النسخ ----------
async def read_dest(client, dst, after):
    return [m async for m in client.iter_messages(dst, reverse=True, min_id=after) if not m.action]


async def forward(client, src, dst, ids):
    """True = تم الإرسال، False = غير قابلة للتحويل (نتخطاها)."""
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


async def wipe(client, dst, msgs, limit):
    """يمسح رسائل نسخناها نحن فقط (بحد أمان على العدد)."""
    if len(msgs) > limit:
        raise Fatal(f"في الوجهة {len(msgs)} رسالة جديدة (المتوقع ≤ {limit}). "
                    f"رفضت المسح تلقائياً. شغّل MODE='cleanup' للفحص.")
    if msgs:
        await client.delete_messages(dst, [m.id for m in msgs])


async def copy_unit(client, src, dst, ch, cur_dst):
    """ينسخ وحدة (رسالة/ألبوم) ويتحقق منها لوحدها.
    يرجع id آخر رسالة في الوجهة عند النجاح، أو None لو الوحدة غير قابلة للنسخ (تُتخطى وتُسجل)."""
    ids = [m.id for m in ch]
    hard = []
    for attempt in range(1, C.VERIFY_RETRIES + 2):
        if not await forward(client, src, dst, ids):
            log(f"تخطي {ids[0]}-{ids[-1]} (غير قابلة للتحويل)")
            return None
        sent = await read_dest(client, dst, cur_dst)
        hard, soft = verify(ch, sent)
        if not hard:
            if soft:
                log(f"تنبيه (مقبول) {ids[0]}-{ids[-1]}:", *soft[:3], sep="\n  ")
            return sent[-1].id
        log(f"فشل التحقق {ids[0]}-{ids[-1]} (محاولة {attempt}):", *hard[:5], sep="\n  ")
        await wipe(client, dst, sent, len(ch) + 5)  # نمسح نسخنا الخاطئة فقط
        await asyncio.sleep(random.uniform(5, 10))
    log(f"تخطي نهائي {ids[0]}-{ids[-1]} بعد تكرار الفشل. السبب:", *hard[:5], sep="\n  ")
    return None


async def commit(client, st, last_src, last_dst, n, skipped=()):
    st["skipped"] = st.get("skipped", []) + [list(s) for s in skipped]
    st.update(last_src_id=last_src, last_dst_id=last_dst, inflight=None, copied=st["copied"] + n)
    await save_state(client, st)


async def copy_batch(client, src, dst, st, ids):
    # نعيد جلب الرسائل مباشرة قبل التحويل (لو انحذف شيء في الأثناء)
    fresh = [m for m in await client.get_messages(src, ids=ids) if m and not m.action]
    if not fresh:
        return await commit(client, st, ids[-1], st["last_dst_id"], 0)
    st["inflight"] = [m.id for m in fresh]
    await save_state(client, st)  # نسجل النية قبل الإرسال لنتعافى لو انقطع التشغيل
    cur_dst, n_ok, skipped = st["last_dst_id"], 0, []
    for ch in chunks(fresh):
        res = await copy_unit(client, src, dst, ch, cur_dst)
        if res is None:
            skipped.append([m.id for m in ch])
        else:
            cur_dst, n_ok = res, n_ok + len(ch)
        await asyncio.sleep(random.uniform(*C.UNIT_DELAY))
    await commit(client, st, ids[-1], cur_dst, n_ok, skipped)


async def recover(client, src, dst, st):
    """لو انقطع التشغيل في نص دفعة: لو اللي وصل سليم نكمل من بعده، وإلا نمسح النسخة الناقصة (نسخنا نحن) ونعيد الدفعة."""
    ids = st["inflight"]
    sent = await read_dest(client, dst, st["last_dst_id"])
    if sent:
        srcs = [m for m in await client.get_messages(src, ids=ids) if m and not m.action]
        k = len(sent)
        ok = k <= len(srcs) and not verify(srcs[:k], sent)[0]
        if ok and k < len(srcs):  # لا نقطع ألبوم في النص
            a, b = srcs[k - 1], srcs[k]
            ok = not (a.grouped_id is not None and a.grouped_id == b.grouped_id)
        if ok:
            log(f"تعافي: وصل {k} من {len(srcs)} من الدفعة سليمة، نكمل من بعدها")
            return await commit(client, st, srcs[k - 1].id, sent[-1].id, k)
        log(f"تعافي: {k} رسالة نصف منسوخة لا تطابق، نمسحها ونعيد الدفعة")
        await wipe(client, dst, sent, len(ids) + 5)
    st["inflight"] = None
    await save_state(client, st)


# ---------- تنظيف التكرارات ----------
def same_loose(s, d):
    return ((s.raw_text or "") == (d.raw_text or "")
            and kind(s) == kind(d)
            and (s.grouped_id is None) == (d.grouped_id is None))


def plan_cleanup(srcs, dsts):
    """أطول بداية من الوجهة تطابق المصدر بالترتيب. يرجع (عدد المطابق، ids الوجهة المطابقة)."""
    si, md = 0, []
    for d in dsts:
        if si < len(srcs) and same_loose(srcs[si], d):
            md.append(d.id)
            si += 1
        else:
            break
    # لا نقف في نص ألبوم
    while 0 < si < len(srcs) and srcs[si - 1].grouped_id is not None \
            and srcs[si - 1].grouped_id == srcs[si].grouped_id:
        si -= 1
    return si, md[:si]


async def cleanup(client):
    src = await client.get_entity(C.SOURCE)
    dst = await client.get_entity(C.DEST)
    st = await load_state(client)
    if st is None:
        raise Fatal("ما في حالة محفوظة (COPYSTATE) بالرسائل المحفوظة.")
    skipped = {i for g in st.get("skipped", []) for i in g}
    log("أقرأ المصدر والوجهة...")
    srcs = [m async for m in client.iter_messages(src, reverse=True, max_id=st["last_src_id"] + 1)
            if not m.action and m.id not in skipped]
    dsts = [m async for m in client.iter_messages(dst, reverse=True) if not m.action]
    si, md = plan_cleanup(srcs, dsts)
    keep_dst = md[si - 1] if si else 0
    extra = [m for m in dsts if m.id > keep_dst]
    log(f"الحالة المحفوظة: last_src={st['last_src_id']} copied={st['copied']}")
    log(f"رسائل المصدر المتوقعة: {len(srcs)} | رسائل الوجهة: {len(dsts)} | السليمة المتتابعة: {si}")
    if si == 0 or (st["copied"] and si < 0.9 * st["copied"]):
        raise Fatal("المطابقة أقل بكثير من المتوقع، لن أحذف شيئاً. راجع القنوات/الحالة يدوياً.")
    if extra:
        log(f"المطلوب حذفه: {len(extra)} رسالة (من id={extra[0].id} إلى id={extra[-1].id})")
        log(f"أول رسالة زائدة: {desc(extra[0])}")
    else:
        log("المطلوب حذفه: 0 (ما في تكرارات)")
    if C.CLEANUP_CONFIRM != len(extra):
        log(f"فحص فقط - ما انحذف شيء. للحذف اجعل CLEANUP_CONFIRM = {len(extra)} وأعد النشر.")
        return
    ids = [m.id for m in extra]
    for i in range(0, len(ids), 100):
        while True:
            try:
                await client.delete_messages(dst, ids[i:i + 100])
                break
            except errors.FloodWaitError as e:
                await asyncio.sleep(e.seconds + 5)
        await asyncio.sleep(1.5)
    st.update(last_src_id=srcs[si - 1].id, last_dst_id=keep_dst, inflight=None, copied=si)
    await save_state(client, st)
    log(f"تم حذف {len(ids)} رسالة وضبط الحالة (last_src={st['last_src_id']}). الآن غيّر MODE إلى \"copy\" وأعد النشر.")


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
        if C.MODE == "cleanup":
            try:
                return await cleanup(client)
            except Fatal as e:
                sys.exit(f"توقف: {e}")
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
