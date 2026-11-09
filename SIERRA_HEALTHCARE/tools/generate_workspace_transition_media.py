"""Rebuild original APEX workspace transition artwork (development tool only).

The finished SVG/WebM/MP4 assets are bundled; the application does not run this
script or require ffmpeg. All geometry is original, with no remote media/fonts.
"""
from pathlib import Path
import math
import subprocess

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'app/static/workspaces'
OUT.mkdir(parents=True, exist_ok=True)

FACTORY = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 250" role="img" aria-label="An original Sierra factory with working gears and cartons on a conveyor">
<style>ANIMATION</style>
<defs><linearGradient id="sky" x2="0" y2="1"><stop stop-color="#edf9f7"/><stop offset="1" stop-color="#e2eeec"/></linearGradient></defs>
<rect x="10" y="18" width="460" height="218" rx="32" fill="url(#sky)"/>
<circle cx="405" cy="60" r="23" fill="#f8d98c"/>
<path d="M40 81h70M362 98h66" stroke="#fff" stroke-width="14" stroke-linecap="round" opacity=".8"/>
<ellipse cx="241" cy="226" rx="188" ry="9" fill="#bdd4ce"/>
<path d="M84 119v-36h22v36m19 0V67h23v52" fill="#52756f"/>
<g class="puff" fill="#bfd9d3"><circle cx="137" cy="50" r="10"/><circle cx="145" cy="39" r="7"/><circle cx="99" cy="65" r="8"/></g>
<path d="M64 143v-23l69-35v35l65-35v35h67v91H64Z" fill="#fafdfb" stroke="#244e4a" stroke-width="3" stroke-linejoin="round"/>
<path d="M64 143h201v13H64z" fill="#23a08f"/>
<g fill="#9ccfc6" stroke="#30655e" stroke-width="3"><rect x="83" y="166" width="30" height="27" rx="4"/><rect x="130" y="166" width="30" height="27" rx="4"/><rect x="177" y="166" width="30" height="27" rx="4"/></g>
<path d="M98 168v23m47-23v23m47-23v23" stroke="#d9ece7" stroke-width="3"/>
<path d="M218 211v-44a14 14 0 0 1 28 0v44" fill="#264f49"/>
<rect x="278" y="133" width="102" height="78" rx="10" fill="#167e72"/>
<rect x="289" y="147" width="80" height="48" rx="7" fill="#d4eee6"/>
<g class="gear gear-one" transform="translate(315 169)"><path d="M-5-19h10l2 6 6-2 5 8-4 5 4 5-5 8-6-2-2 6H-5l-2-6-6 2-5-8 4-5-4-5 5-8 6 2Z" fill="#ecac51"/><circle r="8" fill="#fff8dc"/><circle r="3" fill="#245a51"/></g>
<g class="gear gear-two" transform="translate(347 175)"><path d="M-4-14h8l1 5 5-2 4 7-3 3 3 4-4 7-5-2-1 5H-4l-1-5-5 2-4-7 3-4-3-3 4-7 5 2Z" fill="#32796c"/><circle r="5" fill="#d4eee6"/></g>
<rect x="233" y="204" width="190" height="13" rx="6" fill="#315c55"/>
<g fill="#88b9ab"><circle cx="247" cy="210" r="4"/><circle cx="272" cy="210" r="4"/><circle cx="297" cy="210" r="4"/><circle cx="322" cy="210" r="4"/><circle cx="347" cy="210" r="4"/><circle cx="372" cy="210" r="4"/><circle cx="397" cy="210" r="4"/></g>
<path d="M246 216v10m162-10v10" stroke="#315c55" stroke-width="5"/>
<g class="carton"><rect x="247" y="174" width="31" height="29" rx="3" fill="#e7b271" stroke="#be854c" stroke-width="2"/><path d="M262 175v11m-6 11h12" stroke="#fff3d6" stroke-width="3"/></g>
<g class="carton carton-two"><rect x="310" y="181" width="26" height="22" rx="3" fill="#eac38e" stroke="#be854c" stroke-width="2"/><path d="M323 182v9" stroke="#fff3d6" stroke-width="3"/></g>
<path d="M50 215h17M393 225h37" stroke="#65a08e" stroke-width="4" stroke-linecap="round"/>
</svg>'''
FACTORY_ANIMATION = '''.gear{transform-box:fill-box;transform-origin:center;animation:turn 4s linear infinite}.gear-two{animation-direction:reverse;animation-duration:3s}.carton{animation:carry 3s linear infinite}.carton-two{animation-delay:-1.5s}.puff{animation:breathe 2.8s ease-in-out infinite}@keyframes turn{to{rotate:360deg}}@keyframes carry{0%{translate:0 0;opacity:0}12%,80%{opacity:1}100%{translate:112px 0;opacity:0}}@keyframes breathe{50%{translate:0 -6px;opacity:.45}}@media(prefers-reduced-motion:reduce){*{animation:none!important}}'''
DELIVERY = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 250" role="img" aria-label="An original healthcare delivery van approaching a receiving building">
<style>ANIMATION</style><rect x="10" y="18" width="460" height="218" rx="32" fill="#eaf5f8"/><circle cx="68" cy="63" r="21" fill="#f9d995"/>
<path d="M111 64h65m-87 42h43" stroke="#fff" stroke-width="13" stroke-linecap="round"/>
<path d="M321 92h106v114H321z" fill="#fff" stroke="#3c6775" stroke-width="3"/><path d="M314 91h120" stroke="#2b8498" stroke-width="10" stroke-linecap="round"/>
<path d="M360 103h22v14h14v22h-14v14h-22v-14h-14v-22h14Z" fill="#3a9d9c"/><path d="M355 206v-38h41v38" fill="#a8d0d8"/>
<rect x="27" y="208" width="426" height="18" rx="8" fill="#57767b"/><path d="M43 217h26m25 0h26m25 0h26m25 0h26m25 0h26m25 0h26m25 0h26m25 0h26" stroke="#e2edef" stroke-width="3"/>
<path d="M291 210v-53" stroke="#926f4d" stroke-width="7"/><circle cx="291" cy="154" r="20" fill="#8abd9b"/><circle cx="281" cy="145" r="15" fill="#a5cdb1"/>
<g class="delivery-van"><path d="M68 146h104v-10h44l31 35v35H68Z" fill="#fff" stroke="#315d6a" stroke-width="3" stroke-linejoin="round"/><path d="M176 142h35l23 28h-58Z" fill="#9dcbd8"/><path d="M68 181h178v16H68z" fill="#268d9b"/><path d="M108 151h13v9h9v13h-9v9h-13v-9h-9v-13h9z" fill="#49a9a2"/><rect x="233" y="179" width="11" height="8" rx="2" fill="#f6cf79"/><g class="wheel"><circle cx="98" cy="205" r="14" fill="#294d57"/><circle cx="98" cy="205" r="7" fill="#abc5c9"/><path d="m98 199 0 12m-6-6h12" stroke="#fff" stroke-width="2"/></g><g class="wheel"><circle cx="216" cy="205" r="14" fill="#294d57"/><circle cx="216" cy="205" r="7" fill="#abc5c9"/><path d="m216 199 0 12m-6-6h12" stroke="#fff" stroke-width="2"/></g><rect x="83" y="124" width="31" height="21" rx="3" fill="#e5b57b"/><path d="M98 124v10" stroke="#fff2d2" stroke-width="3"/></g>
</svg>'''
DELIVERY_ANIMATION = '''.delivery-van{animation:drive 3s ease-in-out infinite}.wheel{transform-box:fill-box;transform-origin:center;animation:turn 1.4s linear infinite}@keyframes drive{0%,100%{translate:0 0}50%{translate:30px -1px}}@keyframes turn{to{rotate:360deg}}@media(prefers-reduced-motion:reduce){*{animation:none!important}}'''
(OUT/'factory-cartoon.svg').write_text(FACTORY.replace('ANIMATION',FACTORY_ANIMATION))
(OUT/'factory-still.svg').write_text(FACTORY.replace('ANIMATION',''))
(OUT/'delivery-fallback.svg').write_text(DELIVERY.replace('ANIMATION',DELIVERY_ANIMATION))
(OUT/'delivery-still.svg').write_text(DELIVERY.replace('ANIMATION',''))

WIDTH,HEIGHT,SCALE,FPS,SECONDS=640,320,2,24,6
def frame(number):
    t=number/FPS
    image=Image.new('RGB',(WIDTH*SCALE,HEIGHT*SCALE),'#eaf5f8');d=ImageDraw.Draw(image)
    def poly(points,fill):d.polygon([(int(x*SCALE),int(y*SCALE)) for x,y in points],fill)
    def box(coords,fill,r=0,outline=None,width=1):
        c=tuple(int(v*SCALE) for v in coords)
        if r:d.rounded_rectangle(c,r*SCALE,fill=fill,outline=outline,width=width*SCALE)
        else:d.rectangle(c,fill=fill,outline=outline,width=width*SCALE)
    def circle(cx,cy,r,fill):d.ellipse(tuple(int(v*SCALE) for v in (cx-r,cy-r,cx+r,cy+r)),fill=fill)
    def line(points,fill,width=2):d.line([(int(x*SCALE),int(y*SCALE)) for x,y in points],fill=fill,width=width*SCALE)
    circle(72,61,24,'#f6d78d')
    for x,y in ((150,57),(289,85),(577,48)):
        line([(x,y),(x+47,y)],'#ffffff',13)
        circle(x,y,6,'#ffffff');circle(x+47,y,6,'#ffffff')
    box((0,251,640,320),'#d2e6de')
    box((0,271,640,303),'#55747c')
    for x in range(-80,720,70):line([(x,287),(x+33,287)],'#e1eded',3)
    # A healthcare receiving building, with an original geometric cross mark.
    box((463,106,616,270),'#fcfefd',5,'#4e7d87',2)
    box((453,98,626,112),'#2d8895',4)
    box((517,120,541,170),'#399b99',2)
    box((504,133,554,157),'#399b99',2)
    for x in (480,568):box((x,181,x+29,208),'#bfdfe1',3)
    box((519,216,562,270),'#a8cdd5',2);line([(541,218),(541,269)],'#e8f3f1',2)
    # Trees and the compact receiving sign remain still, while the van moves.
    for x,y in ((396,246),(40,250)):
        line([(x,y),(x,y-48)],'#987b54',6);circle(x,y-58,22,'#8abea0');circle(x-10,y-65,16,'#a2cdb0')
    if t<3.7:x=-188+144*t
    elif t<5.05:x=345
    else:x=345+(t-5.05)*520
    bounce=math.sin(t*12)*0.75 if t<3.7 or t>=5.05 else 0
    y=209+bounce
    # Van box, cab and cargo: no text/font dependency in the rendered clip.
    box((x,y-55,x+126,y+45),'#fbfdfb',8,'#315c68',2)
    poly([(x+125,y-44),(x+173,y-44),(x+203,y-6),(x+203,y+45),(x+125,y+45)],'#fbfdfb')
    line([(x+125,y-44),(x+173,y-44),(x+203,y-6),(x+203,y+45),(x+125,y+45)],'#315c68',2)
    poly([(x+134,y-35),(x+168,y-35),(x+189,y-8),(x+134,y-8)],'#9ac8d5')
    box((x,y+13,x+202,y+32),'#258e9b')
    box((x+48,y-36,x+62,y-2),'#49aaa1',1);box((x+38,y-26,x+72,y-12),'#49aaa1',1)
    box((x+189,y+2,x+200,y+11),'#f8cf79',2)
    box((x+23,y-79,x+56,y-56),'#e7b578',3,'#c08e58',1);line([(x+40,y-78),(x+40,y-68)],'#fff0d2',3)
    for cx in (x+34,x+166):
        cy=y+43;circle(cx,cy,17,'#2d515c');circle(cx,cy,9,'#acc8ce')
        angle=t*7 if t<3.7 or t>=5.05 else 3.7*7
        for j in range(4):
            a=angle+j*math.pi/2;line([(cx,cy),(cx+math.cos(a)*7,cy+math.sin(a)*7)],'#f7fbfa',2)
    # A small carton visibly travels into receiving during the arrival pause.
    if 3.8<t<5.02:
        progress=(t-3.8)/1.22;cx=475+progress*56;cy=238-math.sin(progress*math.pi)*12
        box((cx,cy,cx+22,cy+23),'#e4b780',3);line([(cx+11,cy+1),(cx+11,cy+9)],'#fff1d4',2)
    return image.resize((WIDTH,HEIGHT),Image.Resampling.LANCZOS)

if __name__=='__main__':
    # Raw frames are streamed, so no generated frame/screenshot directory enters
    # the application source. Both codecs have no audio track.
    common=['ffmpeg','-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24',
            '-s',f'{WIDTH}x{HEIGHT}','-r',str(FPS),'-i','pipe:0','-an']
    commands=[common+['-c:v','libvpx-vp9','-crf','35','-b:v','0','-pix_fmt','yuv420p',str(OUT/'healthcare-delivery.webm')],
              common+['-c:v','libx264','-preset','slow','-crf','27','-pix_fmt','yuv420p','-movflags','+faststart',str(OUT/'healthcare-delivery.mp4')]]
    processes=[subprocess.Popen(command,stdin=subprocess.PIPE) for command in commands]
    try:
        for number in range(FPS*SECONDS):
            raw=frame(number).tobytes()
            for process in processes:process.stdin.write(raw)
    finally:
        for process in processes:process.stdin.close()
    for process in processes:
        if process.wait():raise SystemExit('Video encoding failed.')
    for path in sorted(OUT.iterdir()):print(path.name,path.stat().st_size)
