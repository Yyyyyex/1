"""把用户提供的「海盐薄荷」SVG 编译为多尺寸 Windows 图标和托盘帧。"""
import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import resvg_py

ROOT = Path(__file__).resolve().parent
ART = ROOT / 'assets'
SIZES = (16, 20, 24, 28, 32, 40, 48, 64, 96, 128, 256)
PATHS = [node.attrib['d'] for node in ET.parse(ART / 'sea-salt-source.svg').iter()
         if node.tag.endswith('}path')]
# 16–32 px 专用粗体镂空。外轮廓和两半之间的曲线始终使用原始坐标。
SMALL = (
    'M10 41L15.8 22H21.2L27 41H22.6L21.5 36.5H15.4L14.3 41Z'
    'M16.3 33H20.6L18.45 25Z',
    'M48 21H52V25H58V28.5H55Q54 33 52.2 35Q55 37 58.8 38L57 41.5'
    'Q52 40 50 37.5Q47 40 42.6 41.5L41 38Q45 37 47.7 35Q45 32 44.6 28.5'
    'H42V25H48ZM48 28.5Q48.7 31.5 50 32.8Q51.5 31 52 28.5Z'
)


def icon_svg(size=256, state='idle', frame=0, dark=False):
    small = size <= 32
    blue, mint = ('#657F93', '#88A6AF') if state == 'paused' else ('#149DC6', '#22BCA5')
    if small and state != 'paused':
        blue, mint = ('#42BDE2','#4ED4BD') if dark else ('#0683AD','#029F8A')
    colors = (blue, mint)
    phase = frame/12
    defs, parts = [], []
    for i, src in enumerate(PATHS):
        outer = src.split('Z', 1)[0] + 'Z'
        shape = outer + SMALL[i] if small else src
        fill = colors[i]
        if size >= 40 and state == 'idle':
            top = ('#7CDBF2','#86F1D9')[i] if dark else ('#61CFEB','#6BE5CB')[i]
            shade = ('#00739F','#008B80')[i] if not dark else ('#0998BD','#13B299')[i]
            defs.append(f'''<linearGradient id="g{i}" x1="0" y1="0" x2=".56" y2="1">
            <stop stop-color="{top}"/><stop offset=".48" stop-color="{fill}"/>
            <stop offset="1" stop-color="{shade}"/></linearGradient>
            <clipPath id="c{i}"><path d="{shape}" clip-rule="evenodd"/></clipPath>''')
            fill = f'url(#g{i})'
        elif state == 'busy':
            # 移动的窄光带与外缘白点相位同步，字形始终镂空。
            offset = 100*phase-20
            defs.append(f'''<linearGradient id="busy{i}" gradientUnits="userSpaceOnUse"
            x1="{offset-20}" y1="0" x2="{offset+20}" y2="0">
            <stop stop-color="{fill}"/><stop offset=".5" stop-color="#9CF5E9"/>
            <stop offset="1" stop-color="{fill}"/></linearGradient>''')
            fill = f'url(#busy{i})'
        parts.append(f'<path fill-rule="evenodd" d="{shape}" fill="{fill}"/>')
        if size >= 40 and state=='idle':
            parts.append(f'''<g clip-path="url(#c{i})">
            <path d="{outer}" fill="none" stroke="white" stroke-opacity=".34" stroke-width="1.7"/>
            <path d="M2 28Q25 4 64 20V0H2Z" fill="white" opacity=".13"/>
            <path d="M3 50Q40 63 62 33V64H2Z" fill="#B2FFEF" opacity=".17"/>
            </g>''')
    if size >= 48 and state == 'idle':
        parts.append('''<g fill="none" stroke="white" stroke-linecap="round">
        <path d="M9.4 21Q12.4 14.6 19.6 10.3" stroke-width="1.75" opacity=".83"/>
        <path d="M8.1 24.4l-.3 1.2" stroke-width="1.7" opacity=".83"/>
        <path d="M36.6 7.4Q47 8.9 52.8 16.7" stroke-width="1.25" opacity=".6"/>
        <path d="M47 49.7Q53.1 45.2 55.5 39.6" stroke-width="1.25" opacity=".49"/></g>''')
    if state == 'busy':
        angle = math.tau*phase - math.pi/2
        x, y = 32 + 26*math.cos(angle), 31 + 26*math.sin(angle)
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="#FFFFFF" stroke="#055975" stroke-width="2"/>')
    elif state in ('paused', 'error'):
        color = '#E87520' if state == 'paused' else '#D93652'
        sign = ('M44 43h4v14h-4zM52 43h4v14h-4z' if state=='paused' else
                'M48 42h4v10h-4zM48 54h4v4h-4z')
        parts.append(f'''<circle cx="50" cy="50" r="12.5" fill="{color}" stroke="white" stroke-width="2"/>
        <path d="{sign}" fill="white"/>''')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
            + '<defs>'+''.join(defs)+'</defs>'+''.join(parts)+'</svg>')


def compile_ico(path, state='idle', frame=0, dark=False):
    sizes = SIZES if state == 'idle' else SIZES[:8]
    directory = bytearray(struct.pack('<HHH',0,1,len(sizes)))
    data = bytearray()
    for size in sizes:
        png = resvg_py.svg_to_bytes(svg_string=icon_svg(size,state,frame,dark),width=size,height=size)
        directory.extend(struct.pack('<BBBBHHII',size%256,size%256,0,0,1,32,len(png),
                                     6+16*len(sizes)+len(data)))
        data.extend(png)
    path.write_bytes(directory+data)


def main():
    target = ART / 'tray'
    target.mkdir(parents=True, exist_ok=True)
    for name, svg in [('glass',icon_svg()),('glass-dark',icon_svg(dark=True)),('compact',icon_svg(16))]:
        (ART / f'{name}.svg').write_text(svg, encoding='utf8')
    compile_ico(ROOT/'bubble.ico')
    compile_ico(ART/'dark.ico',dark=True)
    for state in ('paused', 'error'):
        compile_ico(target/f'{state}.ico',state)
    for frame in range(12):
        compile_ico(target/f'busy-{frame:02d}.ico','busy',frame)


if __name__ == '__main__':
    main()
