"""Turn a recorded terminal session (run.json) into an animated GIF of a terminal window."""
import json, re, sys
from fontTools.ttLib import TTCollection, TTFont
from PIL import Image, ImageDraw, ImageFont

S = sys.argv[1]
COLS, ROWS, SCALE = 90, int(sys.argv[2]), 2
FS = 13 * SCALE
MENLO = "/System/Library/Fonts/Menlo.ttc"
font = ImageFont.truetype(MENLO, FS, index=0)
bold = ImageFont.truetype(MENLO, FS, index=1)
fallback = ImageFont.truetype("/System/Library/Fonts/Apple Symbols.ttf", FS)
covered = set(TTCollection(MENLO).fonts[0].getBestCmap())
CW = font.getlength("M")
LH = round(FS * 1.5)
PADX, PADY, BAR = 26 * SCALE, 18 * SCALE, 34 * SCALE
W = round(PADX * 2 + CW * COLS)
H = BAR + PADY * 2 + LH * ROWS
BG, FG, WIN = (22, 23, 28), (214, 216, 222), (43, 45, 51)
SGR = {"2": (122, 127, 138), "31": (255, 107, 129), "32": (95, 211, 154), "33": (245, 194, 107),
       "35": (195, 166, 255), "36": (127, 212, 232)}

class Screen:
    def __init__(self):
        self.lines, self.row, self.col, self.style = [[]], 0, 0, (FG, False)
    def put(self, ch):
        line = self.lines[self.row]
        while len(line) < self.col:
            line.append((" ", self.style))
        if self.col < len(line):
            line[self.col] = (ch, self.style)
        else:
            line.append((ch, self.style))
        self.col += 1
    def feed(self, text):
        for tok in re.split(r"(\x1b\[[0-9;?]*[A-Za-z]|\r\n|\r|\n)", text):
            if not tok:
                continue
            if tok in ("\n", "\r\n"):
                self.row += 1; self.col = 0
                if self.row == len(self.lines):
                    self.lines.append([])
            elif tok == "\r":
                self.col = 0
            elif tok.startswith("\x1b["):
                if tok.endswith("K"):
                    del self.lines[self.row][self.col:]
                elif tok.endswith("m"):
                    colour, b = FG, False
                    for c in tok[2:-1].split(";"):
                        if c == "1": b = True
                        elif c in SGR: colour = SGR[c]
                        elif c in ("0", ""): colour, b = FG, False
                    self.style = (colour, b)
            else:
                for ch in tok:
                    self.put(ch)
    def snapshot(self):
        return [list(l) for l in self.lines]

def draw(lines, cursor=None):
    img = Image.new("RGB", (W, H), WIN)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=12 * SCALE, fill=BG)
    for i, c in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)]):
        x = PADX + i * 20 * SCALE
        d.ellipse([x, BAR // 2 - 6 * SCALE, x + 12 * SCALE, BAR // 2 + 6 * SCALE], fill=c)
    title = "npx agent-quotient"
    d.text(((W - font.getlength(title) * 0.85) / 2, BAR // 2), title, fill=(122, 127, 138),
           font=ImageFont.truetype(MENLO, round(FS * 0.85)), anchor="lm")
    visible = lines[-ROWS:]
    for r, line in enumerate(visible):
        y = BAR + PADY + r * LH + LH // 2
        for c, (ch, (colour, b)) in enumerate(line):
            if ch == " ":
                continue
            x = PADX + c * CW
            if ch in "█▏▎▍▌▋▊▉░":  # draw blocks as shapes so bars join up cleanly
                full = {"█": 8, "▏": 1, "▎": 2, "▍": 3, "▌": 4, "▋": 5, "▊": 6, "▉": 7}.get(ch)
                top, bottom = y - LH * 0.33, y + LH * 0.33
                if ch == "░":
                    d.rectangle([x, top, x + CW, bottom], fill=(42, 44, 52))
                else:
                    d.rectangle([x, top, x + CW * full / 8, bottom], fill=colour)
                continue
            if ch in "│─╭╮╰╯":  # box lines as strokes so they join across rows
                mx, lw, r = x + CW / 2, max(2, SCALE), CW / 2
                top, bottom, left, right = y - LH / 2, y + LH / 2, x, x + CW
                if ch == "│":
                    d.line([mx, top, mx, bottom], fill=colour, width=lw)
                elif ch == "─":
                    d.line([left, y, right, y], fill=colour, width=lw)
                else:
                    down = ch in "╭╮"
                    d.line([mx, y + (r if down else -r), mx, bottom if down else top], fill=colour, width=lw)
                    d.line([right if ch in "╭╰" else left, y, mx + (r if ch in "╭╰" else -r), y], fill=colour, width=lw)
                    box = [mx - r if ch in "╮╯" else mx, y - r if ch in "╰╯" else y,
                           mx + r if ch in "╭╰" else mx, y + r if ch in "╭╮" else y]
                    bb = [mx - (2 * r if ch in "╮╯" else 0), y - (2 * r if ch in "╰╯" else 0),
                          mx + (2 * r if ch in "╭╰" else 0), y + (2 * r if ch in "╭╮" else 0)]
                    start = {"╭": 180, "╮": 270, "╰": 90, "╯": 0}[ch]
                    d.arc(bb, start, start + 90, fill=colour, width=lw)
                continue
            f = (bold if b else font) if ord(ch) in covered else fallback
            d.text((x, y), ch, fill=colour, font=f, anchor="lm")
    if cursor:
        r, c = cursor
        r = min(r, ROWS - 1)
        x, y = PADX + c * CW, BAR + PADY + r * LH + LH // 2
        d.rectangle([x, y - LH * 0.38, x + CW * 0.9, y + LH * 0.38], fill=(200, 202, 210))
    return img.resize((W // SCALE, H // SCALE), Image.LANCZOS)

events = json.load(open(S + "/run.json"))
scr = Screen()
frames = []  # (image, ms)
prompt = [("$", (SGR["2"], False)), (" ", (FG, False))]
typed = "npx agent-quotient"
scr.lines = [list(prompt)]
scr.col = 2
frames.append((draw(scr.snapshot(), (0, 2)), 700))
for ch in typed:
    scr.put(ch)
    frames.append((draw(scr.snapshot(), (0, scr.col)), 55))
frames.append((draw(scr.snapshot(), (0, scr.col)), 350))
scr.feed("\n")
last_t = events[0][0]
for t, chunk in events:
    gap = max(0, t - last_t)
    if "y\r\n" in chunk or chunk.strip() == "y":
        frames[-1] = (frames[-1][0], 1600)  # let people read the box before the yes
    scr.feed(chunk)
    ms = int(gap * 1000)
    if frames and ms < 60:
        frames[-1] = (draw(scr.snapshot()), frames[-1][1] + ms)
    else:
        frames.append((draw(scr.snapshot()), max(60, ms)))
    last_t = t
frames[-1] = (frames[-1][0], 9000)  # hold the score card
imgs = [f for f, _ in frames]
durs = [d for _, d in frames]
q = [im.quantize(colors=128, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE) for im in imgs]
q[0].save(S + "/aq-demo.gif", save_all=True, append_images=q[1:], duration=durs, loop=0, optimize=True, disposal=1)
imgs[-1].save(S + "/last.png")
mid = next(i for i, im in enumerate(imgs) if i > len(imgs) // 2)
imgs[mid].save(S + "/mid.png")
print("final screen lines:", len(scr.lines))
print(len(frames), "frames", sum(durs) / 1000, "s", W // SCALE, "x", H // SCALE)
