# Third-party notices

TDXView's own code is provided under the repository's MIT License (see [LICENSE](LICENSE)). It includes or derives from the following open-source projects:

## Microsoft Qlib — Alpha158 definitions

- Project: https://github.com/microsoft/qlib
- Reference version: **0.9.7**
- License: **MIT**
- Copyright: Copyright (c) Microsoft Corporation
- What is used: the Alpha158 feature list, 29 rolling operator definitions and formulas, KBar formulas, label expression, and rolling/regression semantics (see `app/worker/qlib_alpha158.py` and `docs/FACTOR_LIBRARY.md`). No Qlib package or runtime is bundled; the formulas are reimplemented with NumPy/Pandas and independently tested.

The MIT License text applicable to Qlib:

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## JavaScript dependencies

Bundled in `app/package.json` / `app/package-lock.json`:

| Package | Version | License |
|---|---|---|
| Electron | 45.8.2 | MIT |
| React / React DOM | 19.3.1 | MIT |
| lightweight-charts | 5.4.0 | Apache-2.0 |
| lucide-react | 1.94.0 | ISC |
| Vite (dev) | 7.3.8 | MIT |
| TypeScript (dev) | 5.9.3 | Apache-2.0 |
| electron-builder (dev) | 26.18.0 | MIT |

Full license texts are included in `app/node_modules/<package>/LICENSE*` after `npm install`. `lightweight-charts` is © TradingView, Inc. and is used under the Apache License 2.0. TDXView is an independent, unofficial project and is **not affiliated with or endorsed by TradingView**.

## Python dependencies (resolved on the host)

| Package | License |
|---|---|
| DuckDB | MIT |
| NumPy | BSD-3-Clause |
| Pandas | BSD-3-Clause |
| Pillow (icon generation only, dev) | MIT-CMU |

These Python libraries are not vendored in this repository (apart from their presence in a developer's local environment). Their license metadata is available from the installed distributions.

## Data

The Parquet warehouse under `data/warehouse/2026_12_parquet` is a local snapshot inherited from the `opentdx` workspace. It is not a public dataset, is not redistributed under an open-data license by this repository, and its upstream terms remain with the original data provider. The repository's `.gitignore` excludes `/data/` from version control. TDXView displays the raw snapshot as-is (unadjusted prices) and makes no claim of exchange-grade accuracy.
