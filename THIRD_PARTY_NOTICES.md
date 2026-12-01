# Third-party notices

## python-sgp4

The deep-space (high-orbit) part of `custom_components/satellitetracker_local/orbit.py` was written
following the `sgp4` Python library by Brandon Rhodes, https://github.com/brandon-rhodes/python-sgp4,
which is itself a translation of the reference code published with Vallado, Crawford, Hujsak and
Kelso, "Revisiting Spacetrack Report #3" (AIAA 2006-6753). The code here is restructured and
re-commented, but the equations and constants are the same, so that library's licence is
reproduced below.

```
The MIT License (MIT)
Copyright © 2012–2016 Brandon Rhodes

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```
