# Wuyou28 Icon Resources

The supplied blue rounded-square glass `28` artwork is the only brand master.
No alternate logo or wordmark is used.

## Stable entry points

- `../wuyou28.ico`: Windows desktop and shortcut icon, with 256/128/64/48/32/16 frames.
- `../app_icon.ico`: executable and Qt application icon, with the same frame set.
- `../startup_logo.png`: 512 px startup artwork.
- `../about_logo.png`: 256 px about-dialog artwork.
- `brand/wuyou28_master.png`: transparent lossless master derived from the supplied artwork.
- `tray/*.ico`: running, paused, and error tray variants.
- `navigation/*.svg`: sidebar and operational navigation icons.
- `status/*.svg`: success, running, warning, and error icons.
- `actions/*.svg`: reusable toolbar and table-action icons.

## Visual specification

- Brand artwork: unchanged blue gradient tile and white glass `28`.
- UI icons: Lucide paths, 32 px canvas, 1.8 px rounded stroke.
- Primary color: `#1F5EFF`.
- Tile surface: `#F5F8FF`; border: `#DCE7FF`.
- No labels, gradients, shadows, or decorative elements in UI glyphs.

The SVG files include accessible Chinese `<title>` elements and remain clear at
16, 20, 24, 32, and 48 px. Lucide icons are distributed under the ISC license;
see `LUCIDE_LICENSE.txt`.
