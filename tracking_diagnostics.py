"""Bounded, local-only diagnostics. No ambient user data is inspected or serialized."""
from dataclasses import dataclass
import io, json, math, queue, threading, time, uuid
from pathlib import Path
from datetime import datetime, timezone

MAX_SESSIONS, MAX_JSONL, MAX_IMAGES, MAX_IMAGE_COUNT, QUEUE_SIZE = 16, 4*1024*1024, 12*1024*1024, 120, 64
KEY_EVENTS = frozenset({'lost', 'rejected', 'mask_hit', 'coarse_candidate', 'locked'})
@dataclass(frozen=True)
class DiagnosticEvent:
    event:str; elapsed_ms:float; sample_id:str; stage:str=''; reason:str=''; backend:str=''; generation:int|None=None; source:str=''; candidate_count:int|None=None; scores:tuple|None=None; timings_ms:tuple|None=None; candidate_xy:tuple|None=None; trusted_xy:tuple|None=None

def _number(v): return v if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) else None
def _xy(v):
    if not isinstance(v,(tuple,list)) or len(v)!=2:return None
    try: out=tuple(float(x) for x in v)
    except (TypeError,ValueError):return None
    return out if all(math.isfinite(x) for x in out) else None
class DiagnosticSession:
    def __init__(self,root,*,flags,screenshots=True,coordinates=True, writer_hook=None):
        self.writer_hook=writer_hook
        self.root=Path(root); self.flags={k:bool(flags.get(k)) for k in ('experimental_boss','experimental_egg','experimental_coarse')}; self.enabled=any(self.flags.values()) or bool(flags.get('record_diagnostics'))
        self.screenshots=bool(screenshots and flags.get('diagnostic_screenshots',True)); self.coordinates=bool(coordinates and flags.get('diagnostic_coordinates',True)); self.errors=queue.Queue(maxsize=1); self.q=queue.Queue(maxsize=QUEUE_SIZE); self.stop=threading.Event(); self._writer_failed=False; self._sessions_full=False; self.drops=0; self.last={}; self.path=None
        if self.enabled:self.session_id=uuid.uuid4().hex; self.worker=threading.Thread(target=self._run,name='diagnostic-writer',daemon=True); self.worker.start()
    def emit(self,event:DiagnosticEvent,*,sample_rgb=None):
        if not self.enabled:return False
        if not isinstance(event,DiagnosticEvent):raise TypeError('event must be DiagnosticEvent')
        if self._writer_failed or self._sessions_full:return False
        frame=None
        if sample_rgb is not None:
            if not self.screenshots:return False
            if not isinstance(sample_rgb,tuple) or len(sample_rgb)!=3:raise ValueError('sample_rgb must be (width,height,RGB bytes)')
            w,h,data=sample_rgb
            if not isinstance(w,int) or not isinstance(h,int) or w<1 or h<1 or w*h>262144 or not isinstance(data,(bytes,bytearray,memoryview)) or len(data)!=w*h*3:raise ValueError('invalid minimap crop')
            frame=(w,h,bytes(data))
        now=time.monotonic(); key=event.event
        if key in self.last and now-self.last[key]<1 and key not in KEY_EVENTS:self.drops+=1;return False
        row={k:v for k,v in {'event':str(event.event)[:80],'elapsed_ms':_number(event.elapsed_ms),'sample_id':str(event.sample_id)[:80],'stage':str(event.stage)[:80],'reason':str(event.reason)[:160],'backend':str(event.backend)[:40],'generation':event.generation if isinstance(event.generation,int) else None,'source':str(event.source)[:40],'candidate_count':event.candidate_count if isinstance(event.candidate_count,int) and event.candidate_count>=0 else None}.items()}
        for f in ('scores','timings_ms'):
            v=getattr(event,f)
            if v is not None:row[f]=[x for x in v[:16] if _number(x) is not None]
        if self.coordinates:
            for f in ('candidate_xy','trusted_xy'):
                v=_xy(getattr(event,f))
                if v is not None:row[f]=v
        if frame and now-self.last.get('_img',0)<1:frame=None
        self.last[key]=now
        if frame:self.last['_img']=now
        if self._writer_failed:return False
        try:self.q.put_nowait((row,frame));return True
        except queue.Full:self.drops+=1;return False
    def _fail(self,e):
        try:self.errors.put_nowait(str(e))
        except queue.Full:pass
        self._writer_failed=True
        self.stop.set()
    def _run(self):
        try:
            if self.writer_hook is not None:
                self.writer_hook()
            self.root.mkdir(parents=True,exist_ok=True)
            resolved=self.root.resolve(strict=True)
            if self.root.is_symlink() or any(parent.is_symlink() for parent in self.root.parents):raise OSError('diagnostic directory may not be redirected')
            if sum(1 for p in self.root.iterdir() if p.is_dir() and p.name.startswith('session-'))>=MAX_SESSIONS:
                self._sessions_full=True
                self._fail(OSError('session limit reached'))
                return
            self.path=self.root/('session-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+self.session_id[:8]);self.path.mkdir(); log=self.path/'events.jsonl'; used=ibytes=count=0
            while not self.stop.is_set() or not self.q.empty():
                try:row,frame=self.q.get(timeout=.05)
                except queue.Empty:continue
                if self.drops:row['dropped_events']=self.drops;self.drops=0
                if frame:
                    from PIL import Image
                    out=io.BytesIO();Image.frombytes('RGB',(frame[0],frame[1]),frame[2]).save(out,format='JPEG',quality=80); data=out.getvalue()
                    if count>=MAX_IMAGE_COUNT or ibytes+len(data)>MAX_IMAGES:self._fail(OSError('image limit reached'));break
                    name=f'image-{count:03d}-{row["sample_id"][:24]}.jpg';(self.path/name).write_bytes(data);row['image_file']=name;ibytes+=len(data);count+=1
                encoded=(json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode('utf-8')
                if used+len(encoded)>MAX_JSONL:self._fail(OSError('JSONL limit reached'));break
                with log.open('ab') as f:f.write(encoded)
                used+=len(encoded)
                if used>=MAX_JSONL or count>=MAX_IMAGE_COUNT or ibytes>=MAX_IMAGES:self._fail(OSError('session limit reached'))
        except Exception as e:self._fail(e)
    def close(self,timeout=.25):
        if self.enabled:self.stop.set();self.worker.join(max(0,timeout))
