import hashlib
import hmac
import json
import os
import re
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont

TZ = ZoneInfo('Europe/Kyiv')
URL = 'https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/kyiv-region.json'
DTEK_URL = 'https://www.dtek-krem.com.ua/ua/shutdowns'
GROUP = os.getenv('DTEK_GROUP') or 'GPV2.1'
STATE = Path('state.json')
TIMEOUT = 20

def parse_direct_page(html, fetched_at):
    match = re.search(r'DisconSchedule\.fact\s*=\s*', html)
    if not match: raise ValueError('DTEK schedule missing')
    fact, _ = json.JSONDecoder().raw_decode(html[match.end():].lstrip())
    if not isinstance(fact, dict) or not isinstance(fact.get('data'), dict):
        raise ValueError('Invalid DTEK schedule')
    return {'regionId':'kyiv-region', 'lastUpdated':fetched_at.isoformat(),
            'lastUpdateStatus':{'ok':True}, 'fact':fact}

def load_direct():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            try:
                page=browser.new_page(locale='uk-UA', timezone_id='Europe/Kyiv')
                response=page.goto(DTEK_URL, wait_until='domcontentloaded', timeout=60000)
                if response is None or not response.ok: raise OSError('DTEK unavailable')
                page.wait_for_timeout(3000)
                return parse_direct_page(page.content(), datetime.now(timezone.utc))
            finally:
                browser.close()
    except Exception as exc:
        raise OSError('Direct DTEK request failed') from exc

def load_data():
    try:
        data=load_direct()
        today=datetime.now(TZ).date()
        available=False
        for stamp, groups in data['fact']['data'].items():
            if datetime.fromtimestamp(int(stamp),TZ).date()==today and GROUP in groups:
                slots(groups[GROUP]); available=True
        if not available: raise ValueError('Today schedule missing')
        print('Source: DTEK direct')
        return data
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        print('Direct DTEK unavailable; checking backup source')
    request = urllib.request.Request(URL, headers={'User-Agent': 'PersonalOutageBot/1.0', 'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        data = json.load(response)
    if data.get('regionId') != 'kyiv-region' or not isinstance(data.get('fact', {}).get('data'), dict):
        raise ValueError('Invalid source data')
    return data

def slots(day):
    result = []
    mapping = {'yes': ('on','on'), 'no': ('off','off'), 'first': ('off','on'), 'second': ('on','off'),
               'maybe': ('maybe','maybe'), 'mfirst': ('maybe','on'), 'msecond': ('on','maybe')}
    if set(day) != {str(i) for i in range(1,25)}:
        raise ValueError('Incomplete schedule')
    for i in range(1,25):
        if day[str(i)] not in mapping: raise ValueError('Unknown schedule value')
        result.extend(mapping[day[str(i)]])
    return result

def intervals(values, kind):
    result=[]; start=None
    for i, value in enumerate(values + [None]):
        if value == kind and start is None: start=i
        if value != kind and start is not None:
            fmt=lambda n: f'{n//2:02d}:{(n%2)*30:02d}'
            result.append(f'{fmt(start)}–{fmt(i)}'); start=None
    return result

def schedule_changes(old, new):
    """Describe changes without guessing how overlapping outages correspond."""
    def runs(values):
        out=[]; start=None
        for i, v in enumerate(values + [None]):
            if v == 'off' and start is None: start=i
            elif v != 'off' and start is not None: out.append((start,i)); start=None
        return out
    def fmt(span):
        a,b=span
        return f'{a//2:02d}:{a%2*30:02d}–{b//2:02d}:{b%2*30:02d}'
    before, after = runs(old), runs(new)
    uncertain=[i for i,(a,b) in enumerate(zip(old,new)) if a!=b and 'maybe' in (a,b)]
    if uncertain:
        return '🟡 Змінилися періоди з можливими відключеннями. Перевірте новий графік.'
    overlaps=lambda a,b: max(a[0],b[0]) < min(a[1],b[1])
    changes=[]; handled_old=set(); handled_new=set()
    for i,a in enumerate(before):
        matches=[j for j,b in enumerate(after) if overlaps(a,b)]
        if len(matches)!=1: continue
        j=matches[0]; b=after[j]
        if sum(overlaps(x,b) for x in before)!=1: continue
        handled_old.add(i); handled_new.add(j)
        if a==b: continue
        if b[0]<=a[0] and b[1]>=a[1]: label='⏳ Відключення подовжили'
        elif b[0]>=a[0] and b[1]<=a[1]: label='⚡️ Відключення скоротили'
        else: label='🕒 Час відключення змінили'
        changes.append(f'{label}: було {fmt(a)}, стало {fmt(b)}.')
    for i,a in enumerate(before):
        if i not in handled_old and not any(overlaps(a,b) for b in after):
            changes.append(f'✅ Скасували відключення: {fmt(a)}.')
    for j,b in enumerate(after):
        if j not in handled_new and not any(overlaps(a,b) for a in before):
            changes.append(f'❌ Додали відключення: {fmt(b)}.')
    if any(i not in handled_old and any(overlaps(a,b) for b in after) for i,a in enumerate(before)):
        changes.append('🕒 Змінилися кілька суміжних відключень. Перевірте новий графік.')
    return '\n'.join(changes) or 'Деталі змін дивіться на графіку.'

def font(size):
    for p in ['/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf','/System/Library/Fonts/Supplemental/Arial.ttf']:
        if Path(p).exists(): return ImageFont.truetype(p,size)
    return ImageFont.load_default()

def render(date, values, updated):
    im=Image.new('RGB',(1000,1330),'#f4f6f8'); d=ImageDraw.Draw(im)
    ink='#172746'; muted='#637184'
    d.rounded_rectangle((30,25,970,1300),28,fill='white')
    d.rounded_rectangle((65,58,217,94),18,fill='#fff1a8')
    d.text((82,64),'ЧЕРГА '+GROUP.replace('GPV',''),font=font(18),fill=ink)
    d.text((65,112),'Графік відключень',font=font(42),fill=ink)
    d.text((66,172),date,font=font(26),fill=muted)
    d.text((66,218),'Плановий графік · кожен рядок — одна година',font=font(19),fill=muted)
    for col in range(2):
        x=65+col*450
        d.rounded_rectangle((x,264,x+420,882),16,fill='#f7f9fb',outline='#dbe1e8',width=2)
        d.text((x+22,282),'ЧАС',font=font(19),fill=muted)
        d.text((x+230,282),'СТАН',font=font(19),fill=muted)
        for row in range(12):
            hour=col*12+row; y=320+row*46
            d.line((x+16,y,x+404,y),fill='#e3e8ee',width=1)
            d.text((x+22,y+10),f'{hour:02d}:00 – {hour+1:02d}:00',font=font(19),fill=ink)
            first, second=values[hour*2:hour*2+2]
            color={'on':'#d7f3e4','off':'#fbdad9','maybe':'#fff0bd'}
            xx=x+200
            if first == second:
                d.rounded_rectangle((xx,y+5,xx+195,y+40),8,fill=color[first])
                label={'on':'Є СВІТЛО','off':'НЕМАЄ СВІТЛА','maybe':'МОЖЛИВО НЕМАЄ'}[first]
                d.text((xx+12,y+13),label,font=font(14),fill=ink)
            else:
                d.rectangle((xx,y+5,xx+195,y+22),fill=color[first])
                d.rectangle((xx,y+23,xx+195,y+40),fill=color[second])
                d.line((xx,y+22,xx+195,y+22),fill='white',width=1)
    d.text((65,915),f"Зі світлом  {values.count('on')/2:g} год",font=font(24),fill='#168453')
    d.text((390,915),f"Без світла  {values.count('off')/2:g} год",font=font(24),fill='#cb4343')
    if values.count('maybe'): d.text((700,920),f"Можливо: {values.count('maybe')/2:g} год",font=font(16),fill='#a87500')
    d.text((65,960),'Поділена клітинка: верх — перші 30 хв, низ — другі 30 хв',font=font(16),fill=muted)
    d.text((65,995),'Планові відключення',font=font(22),fill=ink)
    text=', '.join(intervals(values,'off')) or 'Не заплановано'
    # Wrap long interval lists to keep every interval visible.
    lines=[]; line=''
    for item in text.split(', '):
        candidate=(line+', ' if line else '')+item
        if d.textlength(candidate,font=font(19))>850 and line: lines.append(line); line=item
        else: line=candidate
    if line: lines.append(line)
    for n,line in enumerate(lines): d.text((65,1030+n*25),line,font=font(19),fill=muted)
    footer=max(1110,1035+len(lines)*25)
    d.line((65,footer,935,footer),fill='#e3e8ee',width=2)
    d.text((65,footer+25),f'Оновлено: {updated}',font=font(18),fill=ink)
    d.text((65,footer+55),'ДТЕК · дані через стороннє джерело',font=font(17),fill=muted)
    d.text((65,footer+85),'Фактичне електропостачання може відрізнятися від графіка',font=font(16),fill=muted)
    path=Path('schedule.png'); im.save(path); return path

def telegram(method, fields, photo=None):
    token=os.environ['TELEGRAM_BOT_TOKEN']; boundary='----DtekBotBoundary7c2b'
    body=bytearray()
    def add(name, value, filename=None):
        body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'.encode())
        if filename: body.extend(f'; filename="{filename}"\r\nContent-Type: image/png'.encode())
        body.extend(b'\r\n\r\n'); body.extend(value if isinstance(value,bytes) else str(value).encode()); body.extend(b'\r\n')
    for k,v in fields.items(): add(k,v)
    if photo: add('photo',photo.read_bytes(),'schedule.png')
    body.extend(f'--{boundary}--\r\n'.encode())
    req=urllib.request.Request(f'https://api.telegram.org/bot{token}/{method}',data=bytes(body),headers={'Content-Type':f'multipart/form-data; boundary={boundary}'})
    try:
        with urllib.request.urlopen(req,timeout=TIMEOUT) as resp: result=json.load(resp)
    except Exception: raise RuntimeError('Telegram request failed') from None
    if not result.get('ok'): raise RuntimeError('Telegram rejected request')

def main():
    now=datetime.now(TZ); state=json.loads(STATE.read_text()) if STATE.exists() else {}
    chat=os.environ['TELEGRAM_CHAT_ID']
    recipient=hmac.new(os.environ['TELEGRAM_BOT_TOKEN'].encode(),chat.encode(),hashlib.sha256).hexdigest()
    if state.get('recipient') != recipient:
        state={'recipient':recipient}
    try:
        data=load_data(); last=datetime.fromisoformat(data['lastUpdated'].replace('Z','+00:00'))
        age=(now.astimezone(timezone.utc)-last).total_seconds()
        if age > 3600 or age < -300 or not data.get('lastUpdateStatus',{}).get('ok'):
            raise ValueError('Stale source')
        days={}
        for stamp, groups in data['fact']['data'].items():
            date=datetime.fromtimestamp(int(stamp),TZ).date()
            if date in (now.date()-timedelta(days=1),now.date(),now.date()+timedelta(days=1)) and GROUP in groups:
                days[date.isoformat()]=slots(groups[GROUP])
        if now.date().isoformat() not in days:
            raise ValueError('Today schedule missing')
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        print('Schedule source unavailable or stale; no schedule notifications sent.')
        state['stale']=True; STATE.write_text(json.dumps(state))
        return
    # Publish only the selected queue; never include Telegram credentials or state.
    try:
        public_data = {
            'regionId': 'kyiv-region', 'lastUpdated': data['lastUpdated'],
            'lastUpdateStatus': {'ok': True},
            'fact': {'data': {stamp: {GROUP: groups[GROUP]}
                              for stamp, groups in data['fact']['data'].items()
                              if GROUP in groups and datetime.fromtimestamp(int(stamp), TZ).date().isoformat() in days}}
        }
        Path('home-energy-schedule.tmp').write_text(json.dumps(public_data, ensure_ascii=False))
        Path('home-energy-schedule.tmp').replace('home-energy-schedule.json')
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        print('HOME ENERGY schedule publication failed; continuing bot notifications.')
    state['stale']=False
    for date, values in sorted(days.items()):
        if date < now.date().isoformat(): continue
        digest=hashlib.sha256(json.dumps(values).encode()).hexdigest()
        previous=state.setdefault('days',{}).get(date)
        daily=date==now.date().isoformat() and now.hour>=7 and state.get('daily')!=date
        changed=previous != digest
        if changed or daily:
            display_date=datetime.fromisoformat(date).strftime('%d.%m.%Y')
            caption=('Твій графік відключень оновився 🤓' if changed and previous else
                     f'Привіт, селяни! 🙋🏼‍♂️\nОсь ваш графік відключень на {display_date} 💡')
            old_values=state.get('schedules',{}).get(date)
            if changed and previous and isinstance(old_values,list) and len(old_values)==48:
                caption += '\n\n' + schedule_changes(old_values,values)
                if len(caption)>1024:
                    caption=f'Твій графік відключень оновився 🤓\n\nЗмін багато — дивіться деталі на графіку.'
            telegram('sendPhoto',{'chat_id':chat,'caption':caption},render(date,values,data['fact'].get('update','невідомо')))
            state['days'][date]=digest
            state.setdefault('schedules',{})[date]=values
            if daily: state['daily']=date
            STATE.write_text(json.dumps(state))
        else:
            # Upgrade older state files without sending a duplicate picture.
            state.setdefault('schedules',{})[date]=values
    # Warn about upcoming planned outages; actual transitions come from Deye.
    for date, values in sorted(days.items()):
        if date < now.date().isoformat(): continue
        day=datetime.fromisoformat(date).replace(tzinfo=TZ)
        for i,v in enumerate(values):
            previous = values[i-1] if i else days.get((day.date()-timedelta(days=1)).isoformat(), [None]*48)[-1]
            start=day+timedelta(minutes=30*i); minutes=(start-now).total_seconds()/60
            key=start.isoformat()
            if v=='off' and previous not in ('off',None):
                if 0 < minutes <= 30 and key not in state.get('warned',[]):
                    remaining=max(1,round(minutes))
                    telegram('sendMessage',{'chat_id':chat,'text':f'Агов, у тебе планове відключення світла через {remaining} хвилин ☹️'})
                    state.setdefault('warned',[]).append(key); STATE.write_text(json.dumps(state))
    state['days']={k:v for k,v in state.get('days',{}).items() if k>=now.date().isoformat()}
    state['schedules']={k:v for k,v in state.get('schedules',{}).items() if k>=now.date().isoformat()}
    state['warned']=[k for k in state.get('warned',[]) if datetime.fromisoformat(k)>now-timedelta(days=1)]
    state.pop('events',None)
    STATE.write_text(json.dumps(state))

if __name__=='__main__': main()

