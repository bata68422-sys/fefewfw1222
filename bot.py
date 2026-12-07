import os, time, json, sqlite3, urllib.request, urllib.error, datetime, re

TOKEN = os.environ.get('NETGRAM_BOT_TOKEN')
if not TOKEN:
    raise SystemExit('Set NETGRAM_BOT_TOKEN in your environment')
BASE = 'https://api.netgram.su/bot' + TOKEN + '/'
db = sqlite3.connect(os.environ.get('BOT_DB', 'bot.sqlite3'))
db.execute('CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, owner INTEGER, channel TEXT, body TEXT, due INTEGER, status TEXT DEFAULT "pending")')
db.execute('CREATE TABLE IF NOT EXISTS state (owner INTEGER PRIMARY KEY, step TEXT, channel TEXT, body TEXT)')
db.commit()
def api(method, data=None):
    req = urllib.request.Request(BASE + method, data=json.dumps(data or {}).encode(), headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=40) as response:
        result=json.load(response)
    if not result.get('ok'): raise RuntimeError(result.get('description','API error'))
    return result.get('result')
def send(chat, text):
    return api('sendMessage', {'chat_id':chat,'text':text})
def process(m):
    if m.get('chat',{}).get('type') != 'private' or not m.get('text'): return
    user=m['from']['id']; chat=m['chat']['id']; text=m['text'].strip()
    if text in ['/start','/help']:
        db.execute('DELETE FROM state WHERE owner=?',(user,)); db.commit()
        send(chat,'Планировщик сообщений.\n\nДобавьте бота администратором своего канала с правом публикации.\n/new — создать напоминание\n/list — список заданий\n/cancel — отменить ввод\n\nТестовая версия: оплаты и подписки нет. Время указывайте в UTC.')
        return
    if text=='/cancel':
        db.execute('DELETE FROM state WHERE owner=?',(user,)); db.commit(); send(chat,'Ввод отменён.'); return
    if text=='/list':
        rows=db.execute("SELECT id,channel,due,status FROM jobs WHERE owner=? ORDER BY id DESC LIMIT 10",(user,)).fetchall()
        send(chat,'\n'.join(f'#{i} {c} · {datetime.datetime.fromtimestamp(d,datetime.timezone.utc):%Y-%m-%d %H:%M} UTC · {s}' for i,c,d,s in rows) or 'Заданий пока нет.'); return
    if text=='/new':
        db.execute('INSERT OR REPLACE INTO state(owner,step) VALUES (?,?)',(user,'channel')); db.commit(); send(chat,'Отправьте @имя вашего канала.'); return
    state=db.execute('SELECT step,channel,body FROM state WHERE owner=?',(user,)).fetchone()
    if not state: return
    step,channel,body=state
    if step=='channel':
        if not re.fullmatch(r'@[A-Za-z0-9_]{3,}',text): send(chat,'Укажите канал в формате @username.'); return
        try:
            member=api('getChatMember',{'chat_id':text,'user_id':user})
            if member.get('status') not in ('creator','administrator'): send(chat,'Вы должны быть администратором этого канала.'); return
        except Exception: send(chat,'Не удалось проверить права. Добавьте бота в канал и повторите.'); return
        db.execute('UPDATE state SET step=?,channel=? WHERE owner=?',('body',text,user)); db.commit(); send(chat,'Отправьте текст напоминания.'); return
    if step=='body':
        if len(text)>4000: send(chat,'Текст слишком длинный.'); return
        db.execute('UPDATE state SET step=?,body=? WHERE owner=?',('time',text,user)); db.commit(); send(chat,'Отправьте дату и время по UTC: ГГГГ-ММ-ДД ЧЧ:ММ'); return
    if step=='time':
        try: due=int(datetime.datetime.strptime(text,'%Y-%m-%d %H:%M').replace(tzinfo=datetime.timezone.utc).timestamp())
        except ValueError: send(chat,'Неверный формат. Пример: 2027-01-15 18:30'); return
        if due<=time.time(): send(chat,'Укажите будущее время.'); return
        count=db.execute("SELECT count(*) FROM jobs WHERE owner=? AND status='pending'",(user,)).fetchone()[0]
        if count>=10: send(chat,'Достигнут лимит в 10 запланированных сообщений.'); return
        db.execute('INSERT INTO jobs(owner,channel,body,due) VALUES (?,?,?,?)',(user,channel,body,due)); db.execute('DELETE FROM state WHERE owner=?',(user,)); db.commit(); send(chat,'Сообщение добавлено в расписание.')
def dispatch():
    rows=db.execute("SELECT id,owner,channel,body FROM jobs WHERE status='pending' AND due<=?",(int(time.time()),)).fetchall()
    for id,owner,channel,body in rows:
        try: api('sendMessage',{'chat_id':channel,'text':body}); status='sent'
        except Exception: status='failed'
        db.execute('UPDATE jobs SET status=? WHERE id=?',(status,id)); db.commit()
        if status=='failed':
            try: send(owner,f'Не удалось отправить сообщение #{id}. Проверьте права бота в канале.')
            except Exception: pass
print('Bot started',flush=True)
offset=0
while True:
    try:
        dispatch()
        for update in api('getUpdates',{'offset':offset,'timeout':5}) or []:
            offset=update['update_id']+1
            try: process(update.get('message',{}))
            except Exception as e: print('Update error:',type(e).__name__,flush=True)
    except (OSError,ValueError,RuntimeError) as e:
        print('Connection error:',type(e).__name__,flush=True); time.sleep(5)
