"""Run from the repository root: python -B promo/build_demo.py. All generated material lives under promo/."""
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
from unittest.mock import patch
import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT = Path('promo')
WORK = OUT / 'production'
WORK.mkdir(exist_ok=True)
DB = Path(tempfile.mkdtemp(dir=WORK, prefix='library-'))
os.environ['AZUR_NAV_DATA'] = str(DB)
sys.path.insert(0, '.')
import app
import theme
import overlay

# PrintWindow paints only an HWND owned by this Tk process into our memory bitmap.
# No desktop DC, desktop screenshot or game capture is used.
def shot(widget):
    widget.update()
    user, gdi = ct.windll.user32, ct.windll.gdi32
    def fn(dll, name, ret, args):
        f = getattr(dll, name)
        f.restype, f.argtypes = ret, args
        return f
    handle, num = ct.c_void_p, ct.c_int
    dc = fn(gdi,'CreateCompatibleDC',handle,[handle])(None)
    w,h = widget.winfo_width(),widget.winfo_height()
    class Header(ct.Structure):
        _fields_=[('size',wt.DWORD),('w',wt.LONG),('h',wt.LONG),('planes',wt.WORD),('depth',wt.WORD),('compression',wt.DWORD),('bytes',wt.DWORD),('x',wt.LONG),('y',wt.LONG),('used',wt.DWORD),('important',wt.DWORD)]
    header=Header(40,w,-h,1,32)
    pixels=handle()
    dib=fn(gdi,'CreateDIBSection',handle,[handle,handle,num,ct.POINTER(handle),handle,wt.DWORD])(dc,ct.byref(header),0,ct.byref(pixels),None,0)
    select=fn(gdi,'SelectObject',handle,[handle,handle]); old=select(dc,dib)
    try:
        assert fn(user,'PrintWindow',num,[handle,handle,wt.UINT])(widget.winfo_id(),dc,3)
        im=Image.frombytes('RGB',(w,h),ct.string_at(pixels,w*h*4),'raw','BGRX')
        assert np.asarray(im).std()>8, 'Window did not render'
        return im
    finally:
        select(dc,old);fn(gdi,'DeleteObject',num,[handle])(dib);fn(gdi,'DeleteDC',num,[handle])(dc)

fontdir=Path(os.environ['WINDIR'])/'Fonts'
def font(size,bold=False): return ImageFont.truetype(str(fontdir/('msyhbd.ttc' if bold else 'msyh.ttc')),size)
# Original contour map, generated from an analytic height field.
w,h=940,680
y,x=np.mgrid[:h,:w]; z=np.sin(x/134+y/190)*.5+np.cos(x/213-y/85)*.38+np.sin(y/64+x/200)*.15+.46
bands=np.asarray([[66,123,147],[91,151,166],[129,179,181],[183,204,184],[206,217,182],[189,204,163],[171,192,155],[151,177,144],[132,162,137],[118,151,133]])
img=bands[np.clip(((z+.57)*5).astype(int),0,9)].copy(); img[np.mod((z+.9)*16,1)<.056]=(115,151,146)
terrain=Image.fromarray(img.astype('uint8')); d=ImageDraw.Draw(terrain)
for loc,txt in [((78,102),'望　潮　湾'),((455,150),'北　岬'),((510,510),'白　石　坡')]: d.text(loc,txt,font=font(21),fill='#345a5b')
terrain.save(WORK/'terrain.png')
points=[dict(id=str(i),name=name,category='潮岸植物',x=xx,y=yy) for i,(name,xx,yy) in enumerate([('潮汐草',328,375),('海风花',458,312),('白露果',575,226)],1)]
area=dict(id='demo-coast',version='demo-1',name='潮岸 · 演示地图',image=WORK/'terrain.png',width=w,height=h,points=points)
# Default route preview uses the same original artwork.
terrain.save(WORK/'map.png');(WORK/'map-source.json').write_text(json.dumps({'map_id':'demo-base','version':'1'}))
root=tk.Tk();root.withdraw();theme.apply_theme(root)
with patch.object(app,'ASSETS',WORK), patch('susu_data.areas',return_value=[area]):
    planner=app.App(root)
planner.search_catalog();home=planner.home;home.geometry('1080x690+30+30');root.update()
home.route_name.set('潮岸采集线'); images={}
def save(key,widget): images[key]=shot(widget)
save('home',home);home.category_button.invoke();home.category_checks['潮岸植物'].invoke();home._close_categories();root.update();save('filter',home)
for i,p in enumerate(points):
    xx,yy=map(round,home._xy(p));home.canvas.event_generate('<ButtonPress-1>',x=xx,y=yy);home.canvas.event_generate('<ButtonRelease-1>',x=xx,y=yy);save('pick'+str(i+1),home)
assert len(home.chosen)==3
# Use the real cross-platform F6 Tk binding. The tracking worker is disabled and
# its place is taken by an explicitly labelled synthetic coordinate.
with patch('overlay.WINDOWS',False), patch('overlay._tracking_worker'):
    home.navigate_button.invoke();nav=planner.nav;root.update();nav.position=(358,355);nav.status='已定位';nav._draw();save('nav1',nav.canvas)
    nav.hud.focus_force();root.update();nav.hud.event_generate('<KeyPress-F6>');root.update();assert planner.route['progress']==['done'];assert planner.is_explored(area,points[0]);save('nav2',nav.canvas);nav.close();root.update()
home.refresh_explored();save('bulk1',home)
with patch('tkinter.messagebox.askyesno',return_value=True) as confirm: home.mark_route_button.invoke()
assert confirm.call_count==1 and '新增 2' in confirm.call_args.args[1];assert all(planner.is_explored(area,p) for p in points);assert planner.route['progress']==['done'];save('bulk2',home);root.destroy()

# Compose 1080p editorial frames. Large subtitles are burned into every shot.
navy='#112d39'; white='#eef6ef'; aqua='#8adbc9'; gray='#adc5c6'; gold='#ecc17d'
scenes=[]
def txt(d,xy,text,size,fill=white,b=False):d.text(xy,text,font=font(size,b),fill=fill)
def artwork(canvas,box,im):
    x,y,w,h=box; f=min(w/im.width,h/im.height);im=im.resize((int(im.width*f),int(im.height*f)),Image.Resampling.LANCZOS);canvas.paste(im,(x+(w-im.width)//2,y+(h-im.height)//2))
def card(key,duration,step,title,sub,detail='',crop=None):
    canvas=Image.new('RGB',(1920,1080),navy);d=ImageDraw.Draw(canvas);txt(d,(70,35),'蓝色星原  /  探索导航',34);txt(d,(1460,40),'非官方 · 功能演示',29,gray)
    im=images[key];im=im.crop(crop) if crop else im
    if key.startswith('nav'):
        # Omit the source-mode strip, which assumes a game input when no replay is loaded.
        im=im.crop((0,23,im.width,im.height));artwork(canvas,(90,130,1000,720),im);txt(d,(1160,295),'F6',138,gold,True);txt(d,(1165,475),detail,43);txt(d,(1165,555),'导航示意 · 模拟位置',32,aqua)
    else:
        artwork(canvas,(70,110,1330,766),im);txt(d,(1440,287),step,40,aqua,True)
        for i,s in enumerate(title.split('\n')):txt(d,(1440,365+i*82),s,60,white,True)
        txt(d,(1440,654),'真实界面',33,gold);txt(d,(1440,710),'原创演示地图',30,gray)
    d.line((70,906,1850,906),fill='#567578',width=2);txt(d,(72,943),sub,47,white,True)
    scenes.append((canvas,duration))
card('home',4,'01  /  准备','规划一条\n采集路线','先打开路线首页，给这次采集路线起个名字。')
card('filter',4,'02  /  筛选','选择\n资源类别','勾选资源类别，地图与列表会同时显示匹配的点。')
for i,sec in enumerate([2,2,4],1):card('pick'+str(i),sec,'03  /  选点','点击地图\n连接路线','按想走的顺序，依次点击潮汐草、海风花和白露果。')
card('nav1',5,'','','到达潮汐草后，按 F6 完成当前资源点。','当前目标 · 潮汐草')
card('nav2',5,'','','潮汐草已标为探索完成，下一站是海风花。','下一目标 · 海风花')
card('bulk1',5,'04  /  批量','整条标为\n已探索','返回路线首页，点击「整条标已探索」。',crop=(640,100,1080,655))
card('bulk2',6,'04  /  结果','新增两处\n探索标记','确认后，三个资源点均已探索，当前路线进度保留。',crop=(640,100,1080,655))
end=Image.new('RGB',(1920,1080),navy);d=ImageDraw.Draw(end);txt(d,(110,105),'蓝色星原 · 探索导航',65,white,True);d.line((112,255,1805,255),fill=aqua,width=3)
for yy,text,size,color in [(322,'地图资料来源　© 素素地图 · 素素です',48,white),(421,'https://lsxy.susudesu.com/',49,aqua),(545,'原站原创内容采用 CC BY-NC 4.0 许可。',43,white),(655,'游戏素材版权归上海蛮啾网络科技有限公司。',43,white),(815,'本片使用原创示意底图与模拟位置，仅作非官方、非商业功能演示。',35,gray)]:txt(d,(112,yy),text,size,color)
scenes.append((end,8)); manifest=[]
for i,(frame,duration) in enumerate(scenes):
    name=f'frame{i:02}.png';frame.save(WORK/name);manifest.extend([f"file '{name}'",f'duration {duration}'])
manifest.append(f"file '{name}'");(WORK/'sequence.txt').write_text('\n'.join(manifest),encoding='ascii'); duration=sum(sec for _,sec in scenes)
encoder=os.environ.get('FFMPEG') or next(OUT.glob('.tools/**/ffmpeg*.exe'),'ffmpeg');output=OUT/'探索导航-功能演示.mp4'
subprocess.run([str(encoder),'-y','-v','error','-f','concat','-safe','1','-i',str(WORK/'sequence.txt'),'-vf','fps=25','-t',str(duration),'-an','-c:v','libx264','-preset','fast','-crf','17','-pix_fmt','yuv420p','-movflags','+faststart','-map_metadata','-1',str(output)],check=True)
print('H.264 encoded:',duration,'seconds. F6 0 -> 1, explored 1 -> 3, route progress remains 1.')
