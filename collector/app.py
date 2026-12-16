from __future__ import annotations
import logging, os, re, sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from telethon import TelegramClient, events
from telethon.sessions import StringSession

logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"))
log=logging.getLogger("gift-radar")
UTC=timezone.utc
DB_PATH=Path(os.getenv("DATABASE_PATH","/data/upgrades.sqlite3"))
DB_PATH.parent.mkdir(parents=True,exist_ok=True)
API_ID=int(os.getenv("API_ID","0")); API_HASH=os.getenv("API_HASH","")
SESSION_STRING=os.getenv("TELEGRAM_SESSION","")
SESSION_FILE=os.getenv("TELEGRAM_SESSION_FILE","/data/telegram.session")
WATCH_DIALOGS=[x.strip() for x in os.getenv("WATCH_DIALOGS","").split(",") if x.strip()]
WATCH_ALL=os.getenv("WATCH_ALL_DIALOGS","true").lower() in {"1","true","yes"}
ORIGINS=[x.strip() for x in os.getenv("CORS_ORIGINS","*").split(",") if x.strip()]
client: TelegramClient|None=None
started_at=None

def db():
    c=sqlite3.connect(DB_PATH,timeout=30); c.row_factory=sqlite3.Row; return c
def now(): return datetime.now(UTC)
def iso(d=None): return (d or now()).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00","Z")
def get(o,*names,default=None):
    for n in names:
        v=getattr(o,n,None) if o is not None else None
        if v is not None: return v
    return default
def clean(v): return re.sub(r"\s+"," ",str(v or "")).strip()

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS upgrades(
        id TEXT PRIMARY KEY,gift TEXT NOT NULL,number INTEGER,details TEXT,
        upgrader TEXT,upgrader_name TEXT,chat TEXT,chat_id TEXT,observed_at TEXT NOT NULL,
        source_message_id INTEGER,actor_source TEXT)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_time ON upgrades(observed_at)")

def parse_gift(g):
    title=clean(get(g,"title","name","gift_name",default=""))
    num=get(g,"num","number","gift_num",default=None)
    try: num=int(num) if num is not None else None
    except (ValueError,TypeError): num=None
    attrs=[]
    for a in (get(g,"attributes",default=[]) or []):
        name=clean(get(a,"name","value",default=""))
        if name: attrs.append(name)
        else:
            for field in ("model","pattern","backdrop","symbol"):
                nested=get(a,field)
                n=clean(get(nested,"name",default=""))
                if n: attrs.append(n)
    if not title:
        title=clean(get(get(g,"sticker"),"alt",default="")) or "Telegram Gift"
    return title,num," · ".join(dict.fromkeys(attrs))

def is_real_upgrade(action):
    return (action is not None and action.__class__.__name__=="MessageActionStarGiftUnique" and bool(get(action,"upgrade",default=False)) and not bool(get(action,"craft",default=False)) and not bool(get(action,"refunded",default=False)) and not bool(get(action,"transferred",default=False)) and not bool(get(action,"assigned",default=False)) and not bool(get(action,"from_offer",default=False)))

async def identity(entity):
    if not entity: return None,None
    u=get(entity,"username")
    display=clean(clean(get(entity,"first_name"))+" "+clean(get(entity,"last_name"))) or clean(get(entity,"title"))
    return ("@"+u if u else None), (display or None)

def store(row):
    with db() as c:
        c.execute("""INSERT OR IGNORE INTO upgrades
        (id,gift,number,details,upgrader,upgrader_name,chat,chat_id,observed_at,source_message_id,actor_source)
        VALUES(:id,:gift,:number,:details,:upgrader,:upgrader_name,:chat,:chat_id,:observed_at,:source_message_id,:actor_source)""",row)
        c.execute("DELETE FROM upgrades WHERE observed_at < ?",(iso(now()-timedelta(hours=36)),))

async def handle_message(m):
    action=get(m,"action")
    if not is_real_upgrade(action): return
    gift=get(action,"gift")
    title,num,details=parse_gift(gift)
    if num is None:
        raw=get(gift,"id")
        try: num=int(raw) if raw is not None else None
        except (ValueError,TypeError): num=None
    # Telegram's upgrade action does not identify the user who paid for/performed the upgrade.
    # Do not infer the upgrader from the service-message sender or original gift sender.
    username,display=None,None
    chat_entity=None
    try:
        if get(m,"peer_id"): chat_entity=await client.get_entity(m.peer_id)
    except Exception: pass
    chat=clean(get(chat_entity,"title","username","first_name",default="")) or "Доступный чат"
    chat_id=str(get(chat_entity,"id",default="") or "")
    msg_date=get(m,"date")
    stamp=iso(msg_date.replace(tzinfo=UTC) if msg_date else now())
    # action.from_id is the original gift sender, not necessarily the upgrader.
    store({"id":f"mtproto:{chat_id}:{get(m,'id',default=0)}","gift":title,"number":num,
      "details":details,"upgrader":username,"upgrader_name":display,"chat":chat,"chat_id":chat_id,
      "observed_at":stamp,"source_message_id":get(m,"id"),
      "actor_source":"not_exposed_by_upgrade_action"})
    log.info("Recorded upgrade %s #%s; upgrader identity is not exposed by this action",title,num)

async def selected_dialogs():
    if WATCH_DIALOGS:
        ids=set()
        for v in WATCH_DIALOGS:
            try:
                ent=await client.get_entity(int(v) if v.lstrip("-").isdigit() else v)
                ids.add(int(ent.id))
            except Exception as e: log.error("Cannot resolve dialog %s: %s",v,e)
        return ids
    return None if WATCH_ALL else set()

async def backfill():
    selected=await selected_dialogs()
    if selected==set(): return
    cutoff=now()-timedelta(hours=36)
    async for d in client.iter_dialogs():
        if selected is not None and int(d.id) not in selected: continue
        try:
            async for m in client.iter_messages(d.entity,limit=500):
                if m.date and m.date.replace(tzinfo=UTC)<cutoff: break
                await handle_message(m)
        except Exception as e: log.warning("Backfill %s failed: %s",d.name,e)

@asynccontextmanager
async def lifespan(app):
    global client,started_at
    init_db()
    if API_ID and API_HASH:
        session=StringSession(SESSION_STRING) if SESSION_STRING else SESSION_FILE
        client=TelegramClient(session,API_ID,API_HASH)
        await client.start()
        started_at=iso()
        selected=await selected_dialogs()
        if selected==set(): log.warning("No dialogs selected; set WATCH_ALL_DIALOGS=true or WATCH_DIALOGS")
        else:
            @client.on(events.Raw)
            async def raw_handler(update):
                m=get(update,"message")
                if m is not None: await handle_message(m)
            log.info("MTProto connected; selected dialogs: %s",selected if selected is not None else "all account-visible dialogs")
            await backfill()
    else: log.warning("Set API_ID and API_HASH to enable MTProto collection")
    yield
    if client: await client.disconnect()

app=FastAPI(title="Gift Radar MTProto Collector",version="1.0.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=ORIGINS if ORIGINS!=["*"] else ["*"],allow_credentials=False,allow_methods=["GET"],allow_headers=["*"])

@app.get("/")
def root(): return {"service":"Gift Radar MTProto Collector","health":"/health","feed":"/api/upgrades?hours=36"}
@app.get("/health")
def health():
    return {"ok":True,"collector_connected":bool(client and client.is_connected()),"started_at":started_at,
      "watch_mode":"selected" if WATCH_DIALOGS else ("all_accessible_dialogs" if WATCH_ALL else "none")}
@app.get("/api/upgrades")
def upgrades(hours:int=Query(default=36,ge=1,le=36),limit:int=Query(default=5000,ge=1,le=10000)):
    cutoff=iso(now()-timedelta(hours=hours))
    with db() as c:
        rows=c.execute("""SELECT id,gift,number,details,upgrader,upgrader_name,chat,chat_id,
        observed_at,source_message_id,actor_source FROM upgrades
        WHERE observed_at>=? ORDER BY observed_at DESC LIMIT ?""",(cutoff,limit)).fetchall()
    return {"source":"Gift Radar MTProto collector","window_hours":hours,"updated_at":iso(),
      "count":len(rows),"events":[dict(x) for x in rows]}
