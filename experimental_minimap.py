"""Opt-in, conservative minimap mask experiments and proposal records."""
from dataclasses import dataclass
import math
import cv2
import numpy as np
from minimap_evidence import enough_terrain

@dataclass(frozen=True)
class ExperimentFlags:
    boss: bool = False
    egg: bool = False
    coarse: bool = False
    recovery: bool = False
    continuous: bool = False
    @classmethod
    def from_settings(cls, settings):
        return cls(settings.get('experimental_boss') is True, settings.get('experimental_egg') is True,
                   settings.get('experimental_coarse') is True, settings.get('experimental_recovery') is True,
                   settings.get('experimental_continuous') is True)

def runtime_experiment_flags(settings, *, fast):
    """Neither mask has a production reference; coarse search uses the fast tracker only."""
    return ExperimentFlags(coarse=fast and settings.get('experimental_coarse') is True,
                           recovery=fast and not settings.get('video') and settings.get('experimental_recovery') is True,
                           continuous=fast and not settings.get('video') and settings.get('experimental_continuous') is True)


@dataclass(frozen=True)
class MaskObservation:
    mask: object | None
    outcomes: tuple = ()
    sample_id: str = ''
    captured_at: float | None = None
    generation: int | None = None
    source: str = ''
    reason: str = ''

@dataclass(frozen=True)
class ExperimentDiagnostic:
    phase: str
    reason: str
    source: str
    sample: str
    generation: int | None = None
    captured_at: float | None = None
    candidate: tuple | None = None
    candidate_count: int = 0

def _find_ring(rgb, reference=None):
    h,w=rgb.shape[:2]
    # A color/shape heuristic is not sufficient identity evidence. Boss masks
    # require an explicitly supplied local reference template.
    if reference is None:
        return None
    if reference is not None:
        t=np.asarray(reference)
        if t.ndim!=3 or t.shape[2]!=3 or min(t.shape[:2])<9:return None
        r=cv2.matchTemplate(rgb,t,cv2.TM_CCOEFF_NORMED);_,score,_,(x,y)=cv2.minMaxLoc(r)
        return (x,y,t.shape[1],t.shape[0]) if score>=.92 else None
    hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
    red=((hsv[:,:,0]<9)|(hsv[:,:,0]>171))&(hsv[:,:,1]>120)&(hsv[:,:,2]>100)
    gold=(hsv[:,:,0]>=12)&(hsv[:,:,0]<=35)&(hsv[:,:,1]>110)&(hsv[:,:,2]>130)
    colors=red|gold
    contours,_=cv2.findContours(np.uint8(colors),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    found=[]
    for c in contours:
        x,y,ww,hh=cv2.boundingRect(c)
        if not (14<=ww<=44 and 14<=hh<=44 and .7<=ww/hh<=1.3 and x>0 and y>0 and x+ww<w and y+hh<h):continue
        if abs(x+ww/2-w/2)<18 and abs(y+hh/2-h/2)<18:continue
        roi=colors[y:y+hh,x:x+ww]; sides=[roi[:2].any(),roi[-2:].any(),roi[:,:2].any(),roi[:,-2:].any()]
        interior=rgb[y+3:y+hh-3,x+3:x+ww-3]
        if sum(sides)>=3 and .09<=roi.mean()<=.65 and interior.size and interior.std()>=12:
            # Portrait evidence is mandatory: reject a color-only outline.
            inner_hsv=cv2.cvtColor(interior,cv2.COLOR_RGB2HSV)
            portrait=((inner_hsv[:,:,0]>=3)&(inner_hsv[:,:,0]<=25)&(inner_hsv[:,:,1]>35)&(inner_hsv[:,:,2]>55)).any()
            if portrait: found.append((x,y,ww,hh))
    if not found:
        return None
    found.sort(key=lambda b: b[2]*b[3])
    merged = []
    for box in found:
        x,y,bw,bh=box
        parent=next((i for i,(a,c,aw,ah) in enumerate(merged)
                     if x>=a-2 and y>=c-2 and x+bw<=a+aw+2 and y+bh<=c+ah+2),None)
        if parent is None:
            merged.append(box)
    return merged[0] if len(merged) == 1 else None

class ExperimentalMasker:
    def __init__(self,flags=None,*,boss_reference=None,egg_reference=None):
        self.flags=flags or ExperimentFlags();self.boss_reference=boss_reference;self.egg_reference=egg_reference;self._bright=None
    def update(self,rgb,*,sample_id,captured_at,generation,terrain_shift,base_mask=None):
        f=np.asarray(rgb); outcomes=[];holes=[];source='';reason=''
        if f.dtype!=np.uint8 or f.ndim!=3 or f.shape[2]!=3 or min(f.shape[:2])<40:return MaskObservation(None,(('mask','invalid'),),str(sample_id),captured_at,generation)
        h,w=f.shape[:2]
        if self.flags.boss:
            box=_find_ring(f,self.boss_reference)
            if box:
                x,y,bw,bh=box;p=max(3,round(.15*max(bw,bh)));holes.append((max(0,x-p),max(0,y-p),min(w,x+bw+p),min(h,y+bh+p)));outcomes.append(('boss','hit'));source='boss_structural_frame'
            else:outcomes.append(('boss','ignored'))
        invalid_egg=False
        if self.flags.egg:
            box=_find_ring(f,self.egg_reference);key=(str(sample_id),float(captured_at),generation,f.shape)
            if box:
                self._bright=(key,box);x,y,bw,bh=box;holes.append((x,y,x+bw,y+bh));outcomes.append(('egg','bright'));source='egg_structural_fixture'
            elif self._bright:
                old,box=self._bright;independent=str(sample_id)!=old[0] and captured_at>old[1];dt=captured_at-old[1]
                if terrain_shift is None:valid=False;dx=dy=0
                else:
                    dx = terrain_shift.dx if hasattr(terrain_shift, 'dx') else terrain_shift[0]
                    dy = terrain_shift.dy if hasattr(terrain_shift, 'dy') else terrain_shift[1]
                    support = getattr(terrain_shift, 'support', 0)
                    residual = getattr(terrain_shift, 'residual', 0.)
                    valid=(support >= 8 and math.isfinite(residual) and residual <= 2.25
                           and math.isfinite(dx) and math.isfinite(dy) and math.hypot(dx,dy)<=24)
                if independent and old[2]==generation and old[3]==f.shape and 0<dt<=.55 and valid:
                    x,y,bw,bh=box;x,y=round(x+dx),round(y+dy);holes.append((max(0,x),max(0,y),min(w,x+bw),min(h,y+bh)));outcomes.append(('egg','held'))
                else:outcomes.append(('egg','invalidated'));invalid_egg=True
                self._bright=None
            else:outcomes.append(('egg','no_evidence'))
        if not holes:return MaskObservation(None,tuple(outcomes),str(sample_id),float(captured_at),generation,source,reason)
        base=np.full((h,w),255,np.uint8) if base_mask is None else np.asarray(base_mask).copy()
        if base.shape!=(h,w) or base.dtype!=np.uint8:return MaskObservation(None,tuple(outcomes+[('mask','invalid')]),str(sample_id),captured_at,generation,reason='invalid_mask')
        for x0,y0,x1,y1 in holes:base[y0:y1,x0:x1]=0
        if not enough_terrain(cv2.resize(base,(180,180),interpolation=cv2.INTER_AREA)):
            outcomes.append(('mask','insufficient_terrain'))
            return MaskObservation(None,tuple(outcomes),str(sample_id),captured_at,generation,source,'insufficient_terrain')
        return MaskObservation(None if invalid_egg else base,tuple(outcomes),str(sample_id),float(captured_at),generation,source,reason)

def bounded_coarse_proposal(low_res,refine,*,now,next_allowed,epoch,expected_epoch):
    if now<next_allowed or epoch!=expected_epoch:return (),next_allowed
    out=[]
    for candidate in list(low_res())[:3]:
        result=refine(candidate)
        if result is not None:out.append(result)
    return tuple(out[:1]),now+1.
