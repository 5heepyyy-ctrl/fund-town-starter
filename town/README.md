# Neighbours for your town

Your town fills the map from x = 0 to x = 700. Anything you add here is laid out east of it. You need nothing in this
folder for the town to work.

| Put it here | What it is |
|---|---|
| `districts/<id>.js` | The code that draws one district. Files are laid out in name order. |
| `downtown.js` | Optional. A district that always comes first, right next to your town. |
| `art/<name>.png` | Optional pictures. The code gets them as `TOWN.art.<name>` (a data URL for `image.src`). |
| `feeds/<id>.json` | Optional. What the company in that district says about itself. |

Try it: rename `districts/example.js.txt` to `example.js`, then press **Reload** on the town page (or run
`python -m fund.dashboard`). It adds an empty lot with one visitor.

**Only add district files you have read.** A district is code that runs in your town page. A feed is only text: the page
shows it as plain text and never runs it.

## A district

```js
TOWN.add({
  id: "example",                 // letters, digits, - and _
  name: "The Empty Lot",         // optional: used until the feed gives a name
  w: 200,                        // width in town units, up to 2000
  ground(api, t, x0) { },        // draw streets and buildings, behind everyone
  items(api, t, x0) {            // people and things in front
    return [{ y: 164, d: () => api.drawChar(api.ROW.courier, x0 + 50, 164, null, "example.visitor") }];
  },
});
```

`t` is seconds since the page loaded. `x0` is where your district starts, so draw from `x0` to `x0 + w`. The map is 225
units high, and one unit is 2 canvas pixels. The page redraws everything on every frame, so cover your whole district,
or moving people leave a trail. `api.streets(x0, w)` does that for you.

The roads run east to west at y 73-85 and y 169-180. Keep them there so that your district joins up with the town.

If a district has a mistake in it, the page switches it off, draws plain streets there and writes the reason in the
browser's console. The rest of the town carries on.

## What `api` has

| Name | What it does |
|---|---|
| `streets(x0, w)` | Plain ground, skyline and the two roads. A good first line for `ground`. |
| `R(x, y, w, h, color)`, `px(x, y, color)` | A filled rectangle, one dot. Whole units only. |
| `text(s, x, y, color)`, `textW(s)` | Tiny 3x5 letters, and how wide they will be. A-Z, 0-9 and some punctuation; anything else is a blank. |
| `ticker(s, x, y, w, color, speed)` | A sign with scrolling text, 7 units high. |
| `drawChar(row, x, y, null, key, sheet)` | A person with their feet at (x, y). They walk by themselves when x or y changes. `key` must be unique. |
| `ROW`, `DEGEN_ROW`, `CROWD_SH` | Rows of the town's own people for `drawChar` (`ROW.cio`, `ROW.courier`, ...). With `CROWD_SH` as the sheet, rows 0-5 are townsfolk. |
| `sheet(src)` | Your own people: a picture with 16x24 frames, 4 per row (standing, step A, step B, back view). Call it once, not on every frame, and pass the result to `drawChar`. |
| `g` | The canvas itself, for anything else. Wrap changes in `g.save()` and `g.restore()`. |
| `P`, `H`, `W`, `NOW` | The town's colors, its height, its full width, the clock. |
| `hash(x, y)` | A random-looking number from 0 to 1 that is always the same for the same x and y. |
| `night()` | True while the US stock market is closed. |
| `company(id)` | That company's feed, or `null`. |
| `ours()` | Everything your own town page knows (read only). |

A person whose `key` is `"<district id>.<resident id>"` can be tapped: the town shows a card about them. Tapping
anywhere else in the district opens the company's page.

## A feed

`feeds/example.json` fills those cards. Every part is optional.

```json
{
  "firm": { "name": "Example Partners", "color": "#7fe0d0", "tagline": "We bought a fence." },
  "residents": [
    { "id": "visitor", "name": "Vic", "role": "visitor", "status": "Looking at the lot", "line": "Is it quiet here?" }
  ],
  "fund": { "nav": 10000, "cash": 4000, "holdings": [{ "ticker": "ABC", "shares": 10, "value": 6000 }] },
  "degen": { "equity": 1000 },
  "memo": "We are still unpacking.",
  "events": [{ "time": "09:30", "text": "The fence arrived." }]
}
```

`color` must look like `#7fe0d0`. The numbers are whatever the neighbour wrote; your town doesn't check them.
