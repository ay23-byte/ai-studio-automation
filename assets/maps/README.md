# Map data

| File | Contents | Origin | Terms |
| --- | --- | --- | --- |
| `land-50m.json` | Coastline polygons, simplified to about 0.035 degrees | Natural Earth 1:50m land, read from the npm package `world-atlas` 2.0.2 | Natural Earth: public domain. `world-atlas` packaging: ISC, Copyright 2013-2019 Michael Bostock |
| `places-50m.json` | 1,251 populated places with coordinates | Natural Earth 1:50m populated places | Public domain |

`core/map_scene.py` draws these files. There are deliberately no political boundaries: the repository's
visual rules do not allow unsupported border claims, and a coastline makes none.

The place list is also the check on coordinates. A script may name a place, but the point drawn on the map
uses the coordinates in this file, not the ones a language model wrote.
| `places-supplement-10m.json` | 6,067 further populated places the 1:50m list omits (Chernobyl among them), same fields | Natural Earth 1:10m populated places | Public domain |

`core/map_scene.py` reads the 50m list first and the supplement second. A place in
neither list is named on the map as not plotted; its pin is never placed from a
coordinate a script supplied.
