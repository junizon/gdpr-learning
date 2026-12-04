import hmac
import json
import random
from datetime import datetime, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import streamlit as st

ROOT = Path(__file__).parent
COURSE = json.loads((ROOT / 'curriculum.json').read_text(encoding='utf-8'))
LESSONS = {l['id']:l for l in COURSE['lessons']}
QUESTIONS = {q['id']:(l,q) for l in LESSONS.values() for q in l['questions']}
TZ = ZoneInfo('Europe/Amsterdam')

def today(): return datetime.now(TZ).date().isoformat()
def fresh(): return {'schema':1,'read':[], 'bookmarks':[], 'days':[], 'attempts':{}, 'last':None, 'holiday_breaks':[]}
def secret(key, default=None):
    try: return st.secrets.get(key,default)
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError): return default

def clean_progress(p):
    if not isinstance(p,dict) or p.get('schema') != 1: raise ValueError('Unsupported backup format')
    out=fresh()
    for key in ('read','bookmarks'):
        out[key]=list(dict.fromkeys(x for x in p.get(key,[]) if isinstance(x,str) and x in LESSONS))
    out['days']=sorted(set(date.fromisoformat(x).isoformat() for x in p.get('days',[]) if isinstance(x,str)))
    # Optional field: old Supabase records and exported backups remain compatible.
    out['holiday_breaks']=clean_breaks(p.get('holiday_breaks',[]))
    out['last']=p.get('last') if p.get('last') in LESSONS else None
    for k,v in p.get('attempts',{}).items():
        if k not in QUESTIONS or not isinstance(v,dict): continue
        out['attempts'][k]={'count':max(0,int(v['count'])),'correct':max(0,int(v['correct'])),'last_ok':bool(v['last_ok']), 'confidence':v.get('confidence') if v.get('confidence') in ['Certain','Somewhat certain','Guessing'] else 'Guessing', 'run':max(0,int(v.get('run',0))), 'due':date.fromisoformat(v['due']).isoformat()}
    return out

def load():
    dsn=secret('progress_dsn')
    if dsn:
        import psycopg
        with psycopg.connect(dsn, connect_timeout=8) as conn:
            with conn.cursor() as c:
                c.execute('CREATE TABLE IF NOT EXISTS gdpr_learning_progress (id TEXT PRIMARY KEY, payload JSONB NOT NULL)')
                c.execute('SELECT payload FROM gdpr_learning_progress WHERE id=%s',('personal',))
                row=c.fetchone()
        return clean_progress(row[0]) if row else fresh()
    path=ROOT/'.progress.json'
    return clean_progress(json.loads(path.read_text())) if path.exists() else fresh()

def persist(p):
    dsn=secret('progress_dsn')
    if dsn:
        import psycopg
        from psycopg.types.json import Jsonb
        with psycopg.connect(dsn,connect_timeout=8) as conn:
            with conn.cursor() as c:
                c.execute('INSERT INTO gdpr_learning_progress(id,payload) VALUES (%s,%s) ON CONFLICT(id) DO UPDATE SET payload=EXCLUDED.payload',('personal',Jsonb(p)))
    else:
        path=ROOT/'.progress.json'; tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(p),encoding='utf-8'); tmp.replace(path)

def save(p):
    st.session_state.progress=p
    try: persist(p); st.session_state.save_error=None
    except Exception: st.session_state.save_error='Progress could not be saved to storage. Export a backup before leaving.'

def study(p):
    if today() not in p['days']: p['days'].append(today())

def clean_breaks(items):
    if not isinstance(items,list): return []
    valid=set()
    for item in items:
        if not isinstance(item,dict): continue
        try:
            start=date.fromisoformat(item['start'])
            end=date.fromisoformat(item['end'])
        except (KeyError,TypeError,ValueError):
            continue
        if start<=end: valid.add((start.isoformat(),end.isoformat()))
    return [{'start':a,'end':b} for a,b in sorted(valid)]

def holiday_on(p, day):
    return any(b['start']<=day<=b['end'] for b in p.get('holiday_breaks',[]))

def streak(p):
    now=date.fromisoformat(today())
    days={x for x in p['days'] if x<=now.isoformat()}
    if not days: return 0
    first=date.fromisoformat(min(days))
    d=now; n=0
    # Today's study is not due until the day ends, even after a break.
    if d.isoformat() not in days and not holiday_on(p,d.isoformat()):
        if d<=first: return 0
        d-=timedelta(days=1)
    while d>=first:
        key=d.isoformat()
        if key in days: n+=1
        elif not holiday_on(p,key): break
        if d==first: break
        d-=timedelta(days=1)
    return n

def holiday_summary(p):
    now=today()
    active=[b for b in p.get('holiday_breaks',[]) if b['start']<=now<=b['end']]
    if active:
        return 'Holiday break active through '+max(b['end'] for b in active)+'. Your streak is protected.'
    upcoming=[b for b in p.get('holiday_breaks',[]) if b['start']>now]
    if upcoming:
        b=min(upcoming,key=lambda x:x['start'])
        return "Next holiday break: "+b['start']+" to "+b['end']+"."
    return None

def streak_panel(p):
    now=date.fromisoformat(today())
    days=set(p['days'])
    first=min(days,default=now.isoformat())
    if now.isoformat() in days:
        status, label, detail='done','Studied today','Your study activity is recorded for today.'
    elif holiday_on(p,now.isoformat()):
        status, label, detail='holiday','On holiday today','Your streak is protected. No study required.'
    else:
        status, label, detail='pending','Not studied yet today','Read a new lesson or answer a quiz question to log today.'
    n=streak(p)
    tiles=[]
    for offset in range(6,-1,-1):
        d=now-timedelta(days=offset)
        key=d.isoformat()
        if key in days: state,mark,description='done','✓','Studied'
        elif holiday_on(p,key): state,mark,description='holiday','–','Protected break'
        elif d==now: state,mark,description='pending','○','Not studied yet'
        elif key<first: state,mark,description='empty','·','No study recorded'
        else: state,mark,description='missed','×','Missed'
        current=' today' if d==now else ''
        weekday='Today' if d==now else d.strftime('%a')
        full_date=d.strftime('%d %b %Y')
        tiles.append(f'<div class="streak-day {state}{current}" title="{full_date}: {description}" aria-label="{full_date}: {description}"><span class="streak-weekday">{weekday}</span><span class="streak-mark" aria-hidden="true">{mark}</span><span class="streak-date">{d.day} {d.strftime("%b")}</span></div>')
    st.markdown(f'<section class="streak-panel" aria-label="Daily study and streak"><div class="streak-top"><div><div class="streak-number">{n} <span>day streak</span></div><div class="streak-detail">{detail}</div></div><div class="streak-status {status}">{label}</div></div><div class="streak-week">{"".join(tiles)}</div><div class="streak-legend">✓ Studied &nbsp; – Holiday &nbsp; ○ Pending &nbsp; × Missed</div></section>',unsafe_allow_html=True)

def holiday_controls(p):
    st.subheader('Holiday breaks')
    st.caption('Choose inclusive dates for a holiday or other break. Protected days do not break your streak or count as study days unless you actually study. Your review schedule stays unchanged.')
    now=date.fromisoformat(today())
    with st.form('holiday_dates'):
        start=st.date_input('First day off',value=now,key='holiday_start')
        end=st.date_input('Last day off (inclusive)',value=now+timedelta(days=7),key='holiday_end')
        submitted=st.form_submit_button('Save holiday break',use_container_width=True)
    if submitted:
        if end<start:
            st.error('The last day must be on or after the first day.')
        else:
            breaks=p.get('holiday_breaks',[])
            entry={'start':start.isoformat(),'end':end.isoformat()}
            p['holiday_breaks']=clean_breaks(breaks+[entry])
            save(p); st.rerun()
    summary=holiday_summary(p)
    if summary: st.info(summary)
    for i,b in enumerate(p.get('holiday_breaks',[])):
        status='Past' if b['end']<now.isoformat() else ('Upcoming' if b['start']>now.isoformat() else 'Active')
        st.write(f"**{b['start']} to {b['end']}** · {status}")
        if status=='Active':
            if st.button('Resume studying today',key=f'holiday_resume_{i}'):
                updated=[]
                for x in p.get('holiday_breaks',[]):
                    if x['start']<=now.isoformat()<=x['end']:
                        if x['start']<now.isoformat():
                            updated.append({'start':x['start'],'end':(now-timedelta(days=1)).isoformat()})
                    else: updated.append(x)
                p['holiday_breaks']=clean_breaks(updated)
                save(p); st.rerun()
        elif status=='Upcoming':
            if st.button('Cancel this break',key=f'holiday_cancel_{i}'):
                p['holiday_breaks']=[x for j,x in enumerate(p['holiday_breaks']) if j!=i]
                save(p); st.rerun()
    st.caption('You can also enter past holiday dates if you forgot to plan a break. Days outside saved breaks still need study to maintain the streak.')

def mastered(l,p):
    return all(p['attempts'].get(q['id'],{}).get('last_ok',False) for q in l['questions'])

def refs(items):
    for r in items:
        s=COURSE['sources'][r['source']]
        st.markdown(f"[{s['title']}]({s['url']}) — {r['location']}  \n*{s['type']}*")

def launch(ids):
    ids=list(dict.fromkeys(ids)); random.SystemRandom().shuffle(ids)
    st.session_state.quiz={'ids':ids,'idx':0,'result':None,'score':0,'missed':[],'nonce':random.randrange(10**12)}
    st.session_state.nav='Quiz'; st.rerun()

def goto(page):
    st.session_state.nav=page
    st.rerun()

def open_lesson(lid):
    st.session_state.lesson=lid; st.session_state.nav='Learn'; st.rerun()

def due_ids(p):
    return [k for k,v in p['attempts'].items() if v['due']<=today() and QUESTIONS[k][0]['id'] in p['read']]

st.set_page_config(page_title='GDPR & AI Governance',page_icon='📚',layout='centered',initial_sidebar_state='collapsed')
# Presentation only: keep curriculum, quiz logic and storage unchanged.
st.markdown("""
<style>
.stApp { background: var(--background-color); }
.block-container { max-width: 1000px; padding-top: 2.7rem; padding-bottom: 3rem; }
.study-hero {
    background: linear-gradient(118deg, #173b49 0%, #235566 63%, #306b70 100%);
    border-radius: 17px; padding: 1.65rem 1.85rem; margin-bottom: .65rem;
    color: #fff; position: relative; overflow: hidden;
    border: 1px solid rgba(255,255,255,.09);
}
.study-hero:after { content: ""; position: absolute; width: 220px; height: 220px;
    border: 1px solid rgba(255,255,255,.13); border-radius: 50%; right: -65px; top: -110px;
    box-shadow: 0 0 0 25px rgba(255,255,255,.045), 0 0 0 52px rgba(255,255,255,.035);
    pointer-events: none; }
.study-kicker { font-size: .73rem; font-weight: 650; letter-spacing: .13em; text-transform: uppercase; color: #c3e2dd; margin-bottom: .45rem; }
.study-hero h1 { font-family: Georgia, 'Times New Roman', serif; font-weight: 500; font-size: clamp(1.65rem, 4.5vw, 2.6rem); line-height: 1.17; color: #fff !important; padding: 0; margin: 0 0 .45rem; letter-spacing: -.025em; position: relative; z-index: 1; }
.study-hero p { color: #e0efed; margin: 0; font-size: .94rem; line-height: 1.45; position: relative; z-index: 1; }
[data-testid="stMetric"] { border: 1px solid color-mix(in srgb, currentColor 14%, transparent); border-radius: 12px; padding: .8rem 1rem; background: color-mix(in srgb, #43877e 5%, var(--background-color)); }
[data-testid="stMetricValue"] { font-weight: 600; font-variant-numeric: tabular-nums; }
[data-testid="stVerticalBlockBorderWrapper"] > div { border-radius: 13px; }
[data-testid="stProgress"] [role="progressbar"] > div { background: #368b80 !important; }
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"] { background: #256c64; border-color: #256c64; color: white; }
.stButton > button[kind="primary"]:hover { background: #1d554e; border-color: #1d554e; color: white; }
.stButton > button:not([kind="primary"]):hover { border-color: #368b80; color: #368b80; }
.study-module { display: flex; align-items: center; gap: .55rem; margin-bottom: .1rem; }
.study-module-num { display: inline-flex; align-items: center; justify-content: center; font-size: .76rem; font-weight: 700; border-radius: 8px; width: 2.15rem; height: 2.15rem; flex-shrink: 0; color: var(--module-ink); background: var(--module-bg); }
.study-module-tag { font-size: .72rem; text-transform: uppercase; letter-spacing: .085em; font-weight: 650; opacity: .8; }
@media (max-width: 640px) {
    .block-container { padding: 2.1rem 1rem 2rem; }
    .study-hero { padding: 1.3rem 1.15rem; border-radius: 13px; }
    [data-testid="stMetric"] { padding: .55rem .65rem; }
}

/* Compact, accessible daily study and streak overview. */
.streak-panel { border: 1px solid color-mix(in srgb, currentColor 18%, transparent); border-radius: 14px; padding: .8rem 1rem; margin-bottom: .35rem; }
.streak-top { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: .45rem .8rem; }
.streak-number { font-size: 1.65rem; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums; }
.streak-number span { font-size: .95rem; font-weight: 600; }
.streak-detail { font-size: .85rem; line-height: 1.4; margin-top: .2rem; }
.streak-status { font-weight: 700; font-size: .9rem; padding: .38rem .65rem; border-radius: 8px; line-height: 1.25; }
.streak-status.done, .streak-day.done .streak-mark { background: #dcece4; color: #205f41; }
.streak-status.holiday, .streak-day.holiday .streak-mark { background: #e2e8f6; color: #3d508e; }
.streak-status.pending, .streak-day.pending .streak-mark { background: #faedce; color: #805619; }
.streak-week { display: grid; grid-template-columns: repeat(7,minmax(0,1fr)); gap: .25rem; margin-top: .7rem; }
.streak-day { text-align: center; min-width: 0; padding: .2rem .05rem; border: 1px solid transparent; border-radius: 8px; }
.streak-day.today { border-color: #368b80; font-weight: 700; }
.streak-weekday, .streak-date { display: block; font-size: .69rem; line-height: 1.35; white-space: nowrap; }
.streak-mark { display: grid; place-items: center; font-size: 1.15rem; font-weight: 700; width: 1.8rem; height: 1.8rem; border-radius: 50%; margin: .2rem auto; background: color-mix(in srgb, currentColor 8%, transparent); }
.streak-day.missed .streak-mark { color: #a95249; background: #f7e5e2; }
.streak-day.empty .streak-mark { opacity: .5; }
.streak-legend { font-size: .69rem; opacity: .8; text-align: center; margin-top: .45rem; }
@media (max-width: 640px) {
    .streak-panel { padding: .65rem .55rem; }
    .streak-week { gap: .12rem; }
    .streak-weekday, .streak-date { font-size: .62rem; }
    .streak-mark { width: 1.5rem; height: 1.5rem; }
}

/* Readable study typography on desktop and mobile. */
html { font-size: 19px !important; }
[data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] li,
[data-testid="stMarkdownContainer"] a { font-size: 1rem; line-height: 1.65; }
[data-testid="stCaptionContainer"] p { font-size: .88rem; line-height: 1.5; }
[data-testid="stWidgetLabel"] p,
[data-testid="stRadio"] label p,
[data-baseweb="select"] { font-size: 1rem !important; }
.stButton button p, .stFormSubmitButton button p,
[data-testid="stDownloadButton"] button p { font-size: 1rem; }
.study-hero p { font-size: 1rem; }
.study-kicker, .study-module-tag { font-size: .8rem; }
@media (max-width: 640px) {
    html { font-size: 18px !important; }
    [data-testid="stMarkdownContainer"] p,
    [data-testid="stMarkdownContainer"] li { line-height: 1.6; }
}
</style>
<div class="study-hero">
    <div class="study-kicker">Personal learning studio</div>
    <h1>GDPR &amp; AI Governance</h1>
    <p>Dutch and EU higher education &nbsp;·&nbsp; Learn, practice, revisit.</p>
</div>
""", unsafe_allow_html=True)
password=secret('app_password')
if not isinstance(password,str) or not password:
    st.warning('Access is not configured. Set app_password in Streamlit Secrets before using this app.'); st.stop()
if not st.session_state.get('authenticated'):
    with st.form('login'):
        supplied=st.text_input('Password',type='password'); submit=st.form_submit_button('Sign in')
    if submit:
        if hmac.compare_digest(supplied.encode(),password.encode()):
            st.session_state.authenticated=True; st.rerun()
        else: st.error('Incorrect password.')
    st.stop()
if 'progress' not in st.session_state:
    try: st.session_state.progress=load()
    except Exception as exc:
        # Only display fixed diagnostic labels, never raw connection errors,
        # credentials, hostnames, or connection strings.
        message=str(exc).lower()
        sqlstate=getattr(exc,'sqlstate',None)
        if isinstance(exc, ImportError):
            detail='Database driver is missing.'
        elif 'tenant or user not found' in message:
            detail='Pooler could not find the project or database user. Check the original Session pooler URI.'
        elif sqlstate=='28P01' or 'password authentication failed' in message or 'wrong password' in message:
            detail='Database password authentication failed.'
        elif 'invalid percent-encoded' in message or 'invalid connection' in message or 'missing "=" after' in message or 'invalid uri' in message or 'invalid integer value' in message:
            detail='Connection string format is invalid.'
        elif 'could not translate host name' in message or 'name or service not known' in message or 'name resolution' in message:
            detail='Database hostname could not be resolved.'
        elif 'certificate' in message or 'ssl' in message or 'tls' in message:
            detail='Encrypted database connection failed.'
        elif 'timeout' in message or 'timed out' in message or 'network is unreachable' in message or 'connection refused' in message:
            detail='Database server could not be reached.'
        elif sqlstate=='42501' or 'permission denied' in message:
            detail='Database user does not have the required table permissions.'
        elif isinstance(exc, ValueError):
            detail='Saved progress or database configuration has an invalid format.'
        elif sqlstate and sqlstate.startswith('28'):
            detail='Database authentication failed.'
        else:
            detail='Database operation failed (cause not classified).'
        st.error('Could not load saved progress. '+detail)
        st.stop()
p=st.session_state.progress
if 'nav' not in st.session_state: st.session_state.nav='Home'
if 'lesson' not in st.session_state: st.session_state.lesson=next(iter(LESSONS))
if not secret('progress_dsn'):
    st.caption('Progress storage is temporary. Export a backup in Progress.')
if st.session_state.get('save_error'): st.error(st.session_state.save_error)
# Synchronize widget state before creating widgets; callbacks run before reruns.
pages=['Home','Learn','Quiz','Revision','Progress','Legal library']
def change_nav(): st.session_state.nav=st.session_state.nav_widget
def back_home(): st.session_state.nav='Home'
if st.session_state.nav!='Home':
    st.button('← Back to Home',key='home_top',on_click=back_home)
st.session_state.nav_widget=st.session_state.nav
st.selectbox('Navigate',pages,key='nav_widget',on_change=change_nav)
page=st.session_state.nav
if page in ('Learn','Quiz','Legal library'):
    # Reading size is independent of the navigation and dashboard layout.
    if 'reading_size' not in st.session_state:
        st.session_state.reading_size=22
    def adjust_reading_size(delta):
        st.session_state.reading_size=max(18,min(32,st.session_state.reading_size+delta))
    size=st.session_state.reading_size
    st.markdown("""
    <style>
    [data-testid="stMarkdownContainer"] p,
    [data-testid="stMarkdownContainer"] li,
    [data-testid="stMarkdownContainer"] a {
        font-size: %dpx !important; line-height: 1.65 !important;
    }
    [data-testid="stMarkdownContainer"] strong,
    [data-testid="stMarkdownContainer"] em { font-size: inherit !important; }
    [data-testid="stText"], [data-testid="stText"] pre, [data-testid="stText"] code {
        white-space: pre-wrap !important; overflow-wrap: anywhere;
        font-family: inherit !important; font-size: %dpx !important; line-height: 1.65 !important;
    }
    </style>
    """ % (size, size), unsafe_allow_html=True)
    minus,plus,status=st.columns([1,1,2])
    minus.button('A−',key='reading_smaller',help='Decrease reading text size',disabled=size<=18,on_click=adjust_reading_size,args=(-2,),use_container_width=True)
    plus.button('A+',key='reading_larger',help='Increase reading text size',disabled=size>=32,on_click=adjust_reading_size,args=(2,),use_container_width=True)
    status.caption(f'Reading size: {size} px')
if page=='Home':
    streak_panel(p)
    c1,c2=st.columns(2); c1.metric('Lessons read',f"{len(p['read'])}/{len(LESSONS)}"); c2.metric('Quiz passed',f"{sum(mastered(l,p) for l in LESSONS.values())}/{len(LESSONS)}")
    holiday=holiday_summary(p)
    if holiday: st.caption(holiday)
    if st.button('Plan or manage a holiday break',key='home_holiday',use_container_width=True): goto('Progress')
    if p['last'] and st.button('Resume last lesson',use_container_width=True): open_lesson(p['last'])
    st.subheader('Your learning path')
    module_style = {
        'gdpr': ('01', 'Course', '#dcecea', '#205c55'),
        'ai': ('02', 'Course', '#e3e8f7', '#3d508e'),
        'research': ('04', 'Applied study', '#f0e5f5', '#704583'),
        'education': ('05', 'Applied study', '#f7ebd8', '#805619'),
        'operations': ('06', 'Applied study', '#e4ebf1', '#425d72'),
        'ehds': ('03', 'Course', '#e2eee2', '#376245'),
    }
    modules=COURSE['modules']
    for start in range(0,len(modules),2):
        pair=modules[start:start+2]
        columns=st.columns(2) if len(pair)==2 else [st.container()]
        for col,m in zip(columns,pair):
            items=[l for l in LESSONS.values() if l['module']==m['id']]; n=sum(l['id'] in p['read'] for l in items)
            num,tag,bg,ink=module_style.get(m['id'], ('--','Study','#e4ebf1','#425d72'))
            with col:
                with st.container(border=True):
                    st.markdown(f'<div class="study-module"><span class="study-module-num" style="--module-bg:{bg};--module-ink:{ink}">{num}</span><span class="study-module-tag">{tag}</span></div>',unsafe_allow_html=True)
                    st.subheader(m['title']); st.write(m['description']); st.progress(n/len(items),text=f'{n} of {len(items)} lessons read')
                    if st.button('Open module',key='open_'+m['id'],use_container_width=True): open_lesson(next((l['id'] for l in items if l['id'] not in p['read']),items[0]['id']))
    st.caption(f"Curriculum {COURSE['version']} · prepared {COURSE['reviewed']} · educational material, not institutional policy or case-specific legal advice.")
elif page=='Learn':
    mods={m['id']:m for m in COURSE['modules']}
    current=LESSONS[st.session_state.lesson]
    def change_module():
        st.session_state.lesson=next(l['id'] for l in LESSONS.values() if l['module']==st.session_state.module_widget)
    def change_lesson(): st.session_state.lesson=st.session_state.lesson_widget
    module=current['module']
    st.session_state.module_widget=module
    st.selectbox('Module',list(mods),format_func=lambda k:mods[k]['title'],key='module_widget',on_change=change_module)
    ids=[l['id'] for l in LESSONS.values() if l['module']==module]
    lid=current['id']
    st.session_state.lesson_widget=lid
    st.selectbox('Lesson',ids,format_func=lambda k:('✓ ' if k in p['read'] else '')+LESSONS[k]['title'],key='lesson_widget',on_change=change_lesson)
    l=LESSONS[lid]
    if p['last']!=lid: p['last']=lid; save(p)
    st.header(l['title']); st.caption(l['level']); st.markdown('**Learning objective**'); st.write(l['objective'])
    st.markdown('**Core concepts**')
    for item in l['concepts']: st.markdown('- '+item)
    st.markdown('**University example (fictional)**' if l['module'] in ('research','education','operations') else '**Practical example (fictional)**'); st.write(l['example'])
    st.markdown('**Important nuance**'); st.write(l['nuance'])
    if l.get('terms'):
        with st.expander('Dutch terminology'):
            for k,v in l['terms'].items(): st.markdown(f'**{k}** — {v}')
    with st.expander('Articles, recitals and legal sources',expanded=True): refs(l['references'])
    col1,col2=st.columns(2)
    if col1.button('Remove bookmark' if lid in p['bookmarks'] else 'Bookmark',use_container_width=True):
        if lid in p['bookmarks']: p['bookmarks'].remove(lid)
        else: p['bookmarks'].append(lid)
        save(p); st.rerun()
    if col2.button('Mark as read' if lid not in p['read'] else 'Read ✓',disabled=lid in p['read'],use_container_width=True):
        p['read'].append(lid); study(p); save(p); st.rerun()
    if st.button('Take lesson quiz',disabled=lid not in p['read'],type='primary',use_container_width=True): launch(q['id'] for q in l['questions'])
    if lid not in p['read']: st.caption('Mark the lesson as read to unlock its quiz.')
    if ids.index(lid)<len(ids)-1 and st.button('Next lesson'): open_lesson(ids[ids.index(lid)+1])
    st.button('← Back to Home',key='home_lesson_bottom',on_click=back_home,use_container_width=True)
elif page=='Quiz':
    quiz=st.session_state.get('quiz')
    if not quiz:
        st.header('Practice'); eligible=[l for l in LESSONS.values() if l['id'] in p['read']]
        if not eligible: st.info('Read a lesson first to unlock its quiz.')
        else:
            lid=st.selectbox('Choose a completed lesson',[l['id'] for l in eligible],format_func=lambda k:LESSONS[k]['title'])
            if st.button('Start quiz',type='primary'): launch(q['id'] for q in LESSONS[lid]['questions'])
            st.divider()
            st.subheader('Mixed course practice')
            available={m['id']:m for m in COURSE['modules'] if any(l['module']==m['id'] for l in eligible)}
            mid=st.selectbox('Choose a course or applied module',list(available),format_func=lambda k:available[k]['title'],key='mixed_course')
            pool=[q['id'] for l in eligible if l['module']==mid for q in l['questions']]
            total_lessons=sum(l['module']==mid for l in LESSONS.values())
            read_lessons=sum(l['module']==mid for l in eligible)
            n=min(20,len(pool))
            st.caption(f'{read_lessons} of {total_lessons} lessons read. Practice uses only questions from lessons you have read.')
            if st.button(f'Start mixed practice ({n} questions)',key='course_practice',use_container_width=True): launch(random.sample(pool,n))
    elif quiz['idx']>=len(quiz['ids']):
        st.header('Quiz complete'); st.metric('Score',f"{quiz['score']} / {len(quiz['ids'])}")
        if quiz['missed']:
            st.write('Review the explanations and try the missed questions again.')
            if st.button('Retry missed questions',type='primary'): launch(quiz['missed'])
        else: st.success('All questions correct in this round.')
        if st.button('Finish'): st.session_state.quiz=None; goto('Home')
    else:
        qid=quiz['ids'][quiz['idx']]; l,q=QUESTIONS[qid]; tag=f"{quiz['nonce']}_{quiz['idx']}"
        st.caption(l['title']); st.progress(quiz['idx']/len(quiz['ids']),text=f"Question {quiz['idx']+1} of {len(quiz['ids'])}")
        st.subheader(q['statement'])
        if quiz['result'] is None:
            confidence=st.radio('How confident are you?',['Certain','Somewhat certain','Guessing'],index=None,horizontal=True,key='confidence_'+tag)
            if confidence is None: st.caption('Select your confidence, then answer True or False.')
            c1,c2=st.columns(2); choice=None
            if c1.button('True',key='true_'+tag,use_container_width=True,disabled=confidence is None): choice=True
            if c2.button('False',key='false_'+tag,use_container_width=True,disabled=confidence is None): choice=False
            if choice is not None:
                ok=choice==q['answer']; old=p['attempts'].get(qid,{})
                run=old.get('run',0)+1 if ok and confidence=='Certain' and old.get('confidence')=='Certain' and old.get('last_ok') else int(ok and confidence=='Certain')
                interval=([1,3,7,14,30][min(run-1,4)] if run else (1 if ok and confidence=='Somewhat certain' else 0))
                p['attempts'][qid]={'count':old.get('count',0)+1,'correct':old.get('correct',0)+int(ok),'last_ok':ok,'confidence':confidence,'run':run,'due':(date.fromisoformat(today())+timedelta(days=interval)).isoformat()}
                quiz['result']={'ok':ok,'choice':choice}; quiz['score']+=int(ok)
                if not ok: quiz['missed'].append(qid)
                study(p); save(p); st.rerun()
        else:
            result=quiz['result']; msg=f"{'Correct' if result['ok'] else 'Incorrect'} — {'True' if q['answer'] else 'False'}"
            (st.success if result['ok'] else st.error)(msg)
            st.write(q['explanation']); refs(q['references'])
            if st.button('Next question' if quiz['idx']+1<len(quiz['ids']) else 'See results',type='primary',use_container_width=True):
                quiz['idx']+=1; quiz['result']=None; st.rerun()
        if st.button('Exit quiz'): st.session_state.quiz=None; goto('Home')
elif page=='Revision':
    st.header('Revision'); due=due_ids(p); unlocked=[q['id'] for l in LESSONS.values() if l['id'] in p['read'] for q in l['questions']]
    missed=[k for k in unlocked if k in p['attempts'] and not p['attempts'][k]['last_ok']]
    misconceptions=[k for k in missed if p['attempts'][k]['confidence']=='Certain']
    uncertain=[k for k in unlocked if k in p['attempts'] and p['attempts'][k]['last_ok'] and p['attempts'][k]['confidence']!='Certain']
    st.write('Confident correct answers return after 1, 3, 7, 14 and 30 days. Somewhat certain correct answers return tomorrow. Guessed correct answers and incorrect answers are due immediately.')
    for label,ids,key in [('Due for review',due,'due'),('Incorrect answers',missed,'missed'),('Confident but incorrect',misconceptions,'mis'),('Correct but uncertain',uncertain,'uncertain'),('Mixed practice (up to 10)',random.sample(unlocked,min(10,len(unlocked))),'mix')]:
        st.write(f'**{label}** · {len(ids)} questions')
        if st.button('Start',key='rev_'+key,disabled=not ids): launch(ids)
    st.caption('Only questions from lessons you have marked as read are included.')
elif page=='Progress':
    st.header('My progress'); streak_panel(p); st.write(f"Study days: {len(p['days'])} · Questions attempted: {len(p['attempts'])} / {len(QUESTIONS)}")
    for m in COURSE['modules']:
        items=[l for l in LESSONS.values() if l['module']==m['id']]; n=sum(mastered(l,p) for l in items)
        st.progress(n/len(items),text=f"{m['title']}: {n}/{len(items)} quizzes currently passed")
    holiday_controls(p)
    st.subheader('Bookmarks')
    if not p['bookmarks']: st.caption('No bookmarks yet.')
    for lid in p['bookmarks']:
        if st.button(LESSONS[lid]['title'],key='bookmark_'+lid): open_lesson(lid)
    st.subheader('Backup and restore')
    st.download_button('Export my progress',json.dumps(p,indent=2),file_name='gdpr-progress.json',mime='application/json',use_container_width=True)
    uploaded=st.file_uploader('Restore a progress backup',type='json',help='Only import your own learning-progress JSON. No case files or documents.',key='restore')
    if uploaded is not None:
        if uploaded.size>1_000_000: st.error('Backup exceeds the size limit.')
        else:
            try:
                replacement=clean_progress(json.loads(uploaded.getvalue())); st.warning('Restoring replaces the current learning record. Export the current record first if needed.')
                if st.button('Confirm restore'): save(replacement); st.session_state.quiz=None; st.success('Restored in this session.')
            except (ValueError,TypeError,KeyError,AttributeError): st.error('Invalid learning-progress backup.')
elif page=='Legal library':
    st.header('Legal library'); st.caption('Primary legislation and supporting guidance are distinct. Read the AI Act with its 2026 amendment.')
    term=st.text_input('Search source title or type').casefold().strip()
    for s in COURSE['sources'].values():
        if term in (s['title']+' '+s['type']).casefold(): st.markdown(f"[{s['title']}]({s['url']})  \n*{s['type']}*")
    st.subheader('AI Act timeline')
    st.markdown('- 2 February 2025: prohibitions and literacy provisions.\n- 2 August 2025: general-purpose AI model rules (subject to transition).\n- 27 July 2026: Digital Omnibus entered into force.\n- 2 August 2026: general application date, subject to exceptions.\n- 2 December 2027: general Annex III high-risk application date.\n- 2 August 2028: relevant Annex I product high-risk application date.')
    refs([{'source':'omnibus','location':'Art. 1 (amendments to Art. 113)'},{'source':'timeline','location':'Official implementation dates'}])
    st.caption('Dates checked against the Commission and July 2026 amendment. Recheck before practical use.')
if st.sidebar.button('Sign out'):
    st.session_state.clear(); st.rerun()
