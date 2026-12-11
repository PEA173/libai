# -*- coding: utf-8 -*-
import asyncio, json, time, sys
import httpx, websockets

B = "http://127.0.0.1:8000/api/browser"
SID = "t327-p2"

class Probe:
    def __init__(self):
        self.frames=[]; self.states=[]; self.metas=[]; self.errors=[]; self.t0=time.monotonic()
    async def connect(self):
        self.ws = await websockets.connect("ws://127.0.0.1:8000/api/browser/sessions/%s/stream"%SID, max_size=16*1024*1024)
        self.task=asyncio.create_task(self._reader())
    async def _reader(self):
        try:
            async for msg in self.ws:
                now=time.monotonic()-self.t0
                if isinstance(msg,(bytes,bytearray)):
                    self.frames.append((now,int.from_bytes(msg[0:4],'big'),int.from_bytes(msg[4:8],'big'),len(msg)-8))
                else:
                    m=json.loads(msg)
                    if m.get('t')=='state': self.states.append((now,m))
                    else: self.errors.append(m)
        except Exception as e:
            self.errors.append({'t':'reader-died','message':str(e)})
    async def send(self,payload): await self.ws.send(json.dumps(payload))
    def mark(self): return (len(self.frames),len(self.states),time.monotonic()-self.t0)
    def since(self,mk):
        f0,s0,t0=mk
        return {'frames':len(self.frames)-f0,'bytes':sum(f[3] for f in self.frames[f0:]),
                'states':[s[1].get('url')+' | '+str(s[1].get('title')) for s in self.states[s0:]],
                'secs':round(time.monotonic()-self.t0-t0,2)}

async def ev(p, script, wait=1.2):
    m=p.mark(); await p.send({'type':'evaluate','script':script}); await asyncio.sleep(wait)
    return p.since(m)

async def main():
    c=httpx.Client(timeout=120)
    c.post(B+"/sessions", json={"session_id":SID,"url":"https://example.com","width":1200,"height":800})
    p=Probe(); await p.connect(); await asyncio.sleep(2.5)
    m=p.mark(); await asyncio.sleep(2.0); print("A) idle 2s after connect:", p.since(m))
    # did still endpoint work?
    r=c.post(B+"/sessions/%s/still"%SID); print("still PNG bytes:", len(r.content), r.headers.get('content-type'))

    print("B) scroll attempt on static page:")
    m=p.mark()
    for _ in range(3):
        await p.send({'type':'wheel','dx':0,'dy':300,'x':600,'y':400}); await asyncio.sleep(0.15)
    await asyncio.sleep(1.0)
    print("   after wheel:", p.since(m))

    print("C) navigate to bing then watch:")
    m=p.mark(); c.post(B+"/sessions/%s/navigate"%SID, json={"url":"https://www.bing.com"})
    await asyncio.sleep(5.0); print("   bing:", p.since(m))
    m=p.mark(); await asyncio.sleep(2.0); print("   bing idle2s:", p.since(m))
    m=p.mark()
    for _ in range(3):
        await p.send({'type':'wheel','dx':0,'dy':300,'x':600,'y':400}); await asyncio.sleep(0.15)
    await asyncio.sleep(1.5); print("   bing scroll:", p.since(m))
    print("   scrollY:", (await ev(p, "() => String(window.scrollY) + ' / h=' + document.body.scrollHeight"))['frames'], json.dumps(p.states[-1], ensure_ascii=False)[:0])

    print("D) navigate back to example.com:")
    m=p.mark(); c.post(B+"/sessions/%s/navigate"%SID, json={"url":"https://example.com"})
    await asyncio.sleep(4.0); print("   A again:", p.since(m))
    r=c.post(B+"/sessions/%s/still"%SID); print("   still bytes:", len(r.content))
    print("errors:", p.errors)
    await p.ws.close(); c.delete(B+"/sessions/"+SID); c.close()

asyncio.run(main())
