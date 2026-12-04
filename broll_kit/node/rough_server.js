// Line protocol over stdin/stdout, one JSON object per line.
//   {"op": "rectangle", "args": [...], "o": {...}}  -> [{d, stroke, sw, fill}]   (any rough.js generator op)
//   {"op": "icon", "args": ["notion"]}               -> {title, hex, svg}        (simple-icons by slug;
//                                                       {missing, near: [slugs]} when there is none)
// Paths are rounded to 1 decimal to keep the generated HTML small. Deterministic given o.seed.
const rough = require('roughjs/bundled/rough.cjs.js');
const gen = rough.generator();
let icons = null;
const rl = require('readline').createInterface({ input: process.stdin });
const r1 = (d) => d.replace(/(-?\d+\.\d)\d+/g, '$1');
rl.on('line', (line) => {
  let out;
  try {
    const q = JSON.parse(line);
    if (q.op === 'icon') {
      icons = icons || Object.values(require('simple-icons')).filter((x) => x && x.slug);
      const v = icons.find((x) => x.slug === q.args[0]);
      if (v) out = { title: v.title, hex: v.hex, svg: v.svg };
      else {
        // a slug simple-icons dropped or renamed: offer near slugs (substring either way, or same title)
        const a = String(q.args[0]).toLowerCase();
        const near = icons.filter((x) => x.slug.includes(a) || (a.length > 3 && a.includes(x.slug) && x.slug.length > 2)
          || x.title.toLowerCase().replace(/[^a-z0-9]/g, '') === a).map((x) => x.slug).slice(0, 6);
        out = { missing: true, near };
      }
    } else {
      const dr = gen[q.op](...q.args, q.o);
      out = gen.toPaths(dr).map((p) => ({ d: r1(p.d), stroke: p.stroke, sw: p.strokeWidth, fill: p.fill }));
    }
  } catch (e) {
    out = { error: String(e) };
  }
  process.stdout.write(JSON.stringify(out) + '\n');
});
