# Example dashboard

A "Satellites" dashboard view built from this integration's sensors:

- a wide card counting down to the next pass of any satellite, with a large sky chart;
- one column per satellite with its next five passes, each with a sky chart;
- a radio chip (time above the horizon) and an eye chip on every pass: how long it is visible
  and how bright, "brightness unknown", or "Not visible";
- a Day / Night chip for satellites that take pictures in visible light;
- a golden outline on passes that peak at 45 degrees or more.

The sky charts have north at the top and the horizon as the outer ring. The path runs from the
radio badge (where the satellite rises) to the arrowhead (where it sets). The stretch that can be
seen by eye has a pale halo and an eye badge beside it.

## What you need

- The [button-card](https://github.com/custom-cards/button-card) custom card.
- A dashboard in YAML / raw-editor mode that uses the *sections* view type.

## Using it

1. Open `build_satellites_view.py` and edit the `SATELLITES` list near the bottom: the name to
   show, the entity ID pattern of that satellite's radio-pass sensors (`{n}` stands for 0 to 4),
   and `True` if it takes visible-light pictures.
2. Run it:

       python build_satellites_view.py > satellites-view.json

3. The output has two parts. In your dashboard's raw configuration editor:
   - merge `button_card_templates` into the top level of the dashboard;
   - add `view` to the dashboard's `views` list.

The script only writes JSON. It does not connect to Home Assistant.
