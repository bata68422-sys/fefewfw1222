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
def menu(chat, text, rows):
    return api('sendMessage', dict(chat_id=chat,text=text,reply_markup=dict(keyboard=rows,resize_keyboard=True)))

HOME=[['Новое сообщение','Расписание'],['Мои чаты']]
STYLES={'Как в сообщении':None,'Жирный':'bold','Курсив':'italic','Цитата':'blockquote','Моноширинный':'pre'}
TIMES={'Через 5 минут':5,'Через 15 минут':15,'Через 30 минут':30,'Через час':60}
db.execute('CREATE TABLE IF NOT EXISTS chats(owner INTEGER,id INTEGER,title TEXT,PRIMARY KEY(owner,id))')
for table in ('jobs','state'):
    if 'entities' not in [r[1] for r in db.execute('PRAGMA table_info('+table+')')]:
        db.execute('ALTER TABLE '+table+' ADD COLUMN entities TEXT')
db.commit()

def picker(user,remove=False):
    chats=db.execute('SELECT title,id FROM chats WHERE owner=? ORDER BY title',(user,)).fetchall()
    rows=[[f'{title[:35]} · {cid}'] for title,cid in chats]
    if not remove:
        buttons=[]
        for channel,label,key in [(True,'Добавить канал',1),(False,'Добавить группу',2)]:
            rights=dict(can_manage_chat=True,is_anonymous=False,can_delete_messages=False,can_manage_video_chats=False,can_restrict_members=False,can_promote_members=False,can_change_info=False,can_invite_users=False,can_manage_stories=False,can_post_stories=False,can_edit_stories=False,can_delete_stories=False)
            if channel: rights['can_post_messages']=True
            buttons.append(dict(text=label,request_chat=dict(request_id=key,chat_is_channel=channel,request_title=True,bot_administrator_rights=rights,user_administrator_rights={**rights,'can_promote_members':True})))
        rows.extend([buttons,['Обновить список','Удалить чат']])
    rows.append(['Назад'])
    menu(user,'Выберите чат для удаления' if remove else 'Куда отправить напоминание?',rows)

def process(m):
    if m.get('chat',{}).get('type')!='private': return
    u=m['from']['id']
    t=m.get('text','')
    state=db.execute('SELECT step,channel,body,entities FROM state WHERE owner=?',(u,)).fetchone()
    step,channel,body,rich=state or (None,None,None,None)
    def stage(name):
        db.execute('INSERT INTO state(owner,step) VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET step=excluded.step',(u,name))
        db.commit()
    if t in ('/start','/help','Назад','/cancel'):
        stage('home');menu(u,'Планировщик напоминаний',HOME);return
    if t in ('/new','Новое сообщение','Мои чаты','Обновить список','Удалить чат'):
        remove=t=='Удалить чат'
        stage('remove' if remove else 'channel');picker(u,remove);return
    if t in ('Расписание','/list'):
        rows=db.execute('SELECT channel,due,status FROM jobs WHERE owner=? ORDER BY due DESC LIMIT 10',(u,)).fetchall()
        menu(u,'\n'.join(f'{c} · {datetime.datetime.fromtimestamp(d,datetime.timezone.utc):%d.%m %H:%M} UTC · {s}' for c,d,s in rows) or 'Расписание пусто.',HOME);return
    if step in ('channel','remove'):
        shared=m.get('chat_shared',{})
        cid=shared.get('chat_id')
        if not cid:
            saved=db.execute("SELECT id FROM chats WHERE owner=? AND substr(title,1,35)||' · '||id=?",(u,t)).fetchone()
            if not saved: picker(u,step=='remove');return
            cid=saved[0]
        if step=='remove':
            db.execute('DELETE FROM chats WHERE owner=? AND id=?',(u,cid));stage('channel');picker(u);return
        member=api('getChatMember',dict(chat_id=cid,user_id=u))
        if member.get('status') not in ('creator','administrator'):
            menu(u,'Нужны права администратора.',HOME);return
        title=shared.get('title') or api('getChat',dict(chat_id=cid)).get('title',str(cid))
        db.execute('INSERT OR REPLACE INTO chats VALUES(?,?,?)',(u,cid,title))
        db.execute('UPDATE state SET channel=? WHERE owner=?',(str(cid),u));stage('body')
        menu(u,f'Чат: {title}. Напишите напоминание. Можно выделить фразы прямо в NetGram.',[['Назад']]);return
    if step=='body' and t.strip():
        db.execute('UPDATE state SET body=?,entities=? WHERE owner=?',(t,json.dumps(m.get('entities',[])),u));stage('style')
        menu(u,'Выберите оформление',[['Как в сообщении','Жирный'],['Курсив','Цитата','Моноширинный'],['Назад']]);return
    if step=='style' and t in STYLES:
        entities=json.loads(rich or '[]') if not STYLES[t] else [dict(type=STYLES[t],offset=0,length=len(body.encode('utf-16-le'))//2)]
        api('sendMessage',dict(chat_id=u,text=body,entities=entities))
        db.execute('UPDATE state SET entities=? WHERE owner=?',(json.dumps(entities),u));stage('time')
        menu(u,'Так будет выглядеть пост. Когда отправить? Можно также ввести дату и время по UTC: ГГГГ-ММ-ДД ЧЧ:ММ.',[list(TIMES)[:2],list(TIMES)[2:],['Назад']]);return
    if step=='time':
        try:
            due=int(time.time())+60*TIMES[t] if t in TIMES else int(datetime.datetime.strptime(t,'%Y-%m-%d %H:%M').replace(tzinfo=datetime.timezone.utc).timestamp())
            if due<=time.time(): raise ValueError()
        except ValueError:
            api('sendMessage',dict(chat_id=u,text='Выберите интервал или введите будущую дату по UTC.'));return
        if db.execute("SELECT count(*) FROM jobs WHERE owner=? AND status='pending'",(u,)).fetchone()[0]>=10:
            menu(u,'В очереди уже 10 сообщений.',HOME);return
        db.execute('INSERT INTO jobs(owner,channel,body,entities,due) VALUES(?,?,?,?,?)',(u,channel,body,rich,due));stage('home')
        menu(u,'Сообщение в расписании.',HOME);return
    menu(u,'Выберите действие.',HOME)

def dispatch():
    rows=db.execute("SELECT id,owner,channel,body,entities FROM jobs WHERE status='pending' AND due<=?",(int(time.time()),)).fetchall()
    for id,owner,channel,body,entities in rows:
        try: api('sendMessage',{'chat_id':channel,'text':body,'entities':json.loads(entities or '[]')}); status='sent'
        except Exception: status='failed'
        db.execute('UPDATE jobs SET status=? WHERE id=?',(status,id)); db.commit()
        if status=='failed':
            try: menu(owner,f'Не удалось отправить сообщение #{id}. Проверьте права бота в канале.',HOME)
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

