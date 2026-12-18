# Third-Party Notices — Clearance Check v1.2.15-rc3

This software incorporates open-source libraries, fonts, and logic derived from third-party open-source projects. All trademarks, service marks, and trade names are the property of their respective owners.

---

## 1. Moov Watchman

Portions of the name-similarity routines are derived from Moov Watchman (Apache-2.0).

### Apache License 2.0
Copyright 2024 The Moov Authors

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at:
    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

---

## 2. Noto Sans Typefaces (SIL OFL-1.1)

The Noto Sans fonts bundled for Unicode PDF rendering (Latin, Arabic, and Devanagari scripts) are licensed under the SIL Open Font License 1.1 (OFL-1.1):
Copyright (c) 2015-2026 Google LLC (https://fonts.google.com/noto)
Embedded font assets:
- `assets/fonts/NotoSans-Regular.ttf`
- `assets/fonts/NotoSansArabic-Regular.ttf`
- `assets/fonts/NotoSansDevanagari-Regular.ttf`

Permission is hereby granted, free of charge, to any person obtaining a copy
of the Font Software, to use, study, copy, merge, embed, modify, redistribute,
and sell modified and unmodified copies of the Font Software, subject to the
conditions of the SIL Open Font License 1.1.

---

## 3. ReportLab PDF Generation Library

ReportLab is licensed under the BSD License:
Copyright (c) 2000-2024, ReportLab Inc. All rights reserved.

### Licensing Note & DarkGarden GPL Font Exclusion
ReportLab distribution packages bundle an optional font `DarkGarden` (`DarkGarden-Regular.afm`) licensed under the GNU General Public License v2 (GPLv2). Clearance Check uses standard PostScript/PDF core fonts (Helvetica) together with the bundled SIL OFL-1.1 Noto Sans fonts (`NotoSans-Regular.ttf`, `NotoSansArabic-Regular.ttf`, `NotoSansDevanagari-Regular.ttf`), and explicitly excludes all DarkGarden files in `build.spec` and runtime font registries, ensuring no copyleft font assets are distributed in binary packages.

---

## 5. Streamlit

Streamlit is licensed under the Apache License 2.0:
Copyright 2018-2026 Snowflake Inc.

Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance with the License.

---

## 6. OpenPyXL

OpenPyXL is licensed under the MIT / Expat License:
Copyright (c) 2010 openpyxl

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction.

---

## 7. anyascii Transliteration Library

anyascii is licensed under the ISC License:
Copyright 2020-2024 anyascii

Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby granted.

---

## 8. Metaphone (Double Metaphone)

Metaphone is licensed under the BSD 3-Clause License:
Copyright (c) Andrew Collins. All rights reserved.

---

## 9. RapidFuzz

RapidFuzz string similarity library is licensed under the MIT License:
Copyright (c) 2020-present Max Bachmann.

---

## 10. PyYAML

PyYAML is licensed under the MIT License:
Copyright (c) 2017-2024 Ingy döt Net, Kirill Simonov.

---

## 11. Requests

Requests HTTP library is licensed under the Apache License 2.0:
Copyright 2019 Kenneth Reitz.

---

## 12. pdfplumber

pdfplumber is licensed under the MIT License:
Copyright (c) 2015 Jeremy Singer-Vine.

---

## 13. pywebview

pywebview desktop GUI wrapper is licensed under the BSD 3-Clause License:
Copyright (c) 2014-2024 Roman Sakno and contributors. All rights reserved.

---

## 14. Microsoft Edge WebView2 Runtime

Microsoft Edge WebView2 Runtime is governed by the Microsoft Software License Terms:
Copyright (c) Microsoft Corporation. All rights reserved.
The Evergreen WebView2 Runtime is installed system-wide on Windows 10 and 11, or acquired via the Microsoft Evergreen Bootstrapper under Microsoft's redistribution terms:
https://developer.microsoft.com/en-us/microsoft-edge/webview2/

---

## 15. Inno Setup

Inno Setup installer generator is licensed under the Inno Setup License:
Copyright (C) 1997-2024 Jordan Russell. All rights reserved.
Portions Copyright (C) 2000-2024 Martijn Laan. All rights reserved.

---

## 16. PyInstaller Bootloader

PyInstaller is licensed under the GNU General Public License v2 (GPLv2) with a special Bootloader Exception:
Copyright (c) 2010-2024, PyInstaller Development Team.
Binary distribution is permitted under the terms of the PyInstaller Bootloader Exception.

---

## 17. FollowTheMoney (Library & Schema Only)

FollowTheMoney (`followthemoney` 3.5.9) is licensed under the MIT License:
Copyright (c) 2018-2024 Organized Crime and Corruption Reporting Project (OCCRP) and contributors.
Clearance Check uses the `followthemoney` library and data schema only.

Supporting dependencies incorporated with FollowTheMoney:
- `normality` 2.6.1 (MIT License)
- `banal` 1.0.6 (MIT License)
- `countrynames` 1.15.2 (MIT License)
- `languagecodes` 1.1.1 (MIT License)
- `fingerprints` 1.2.3 (MIT License)
- `prefixdate` 0.5.0 (MIT License)
- `pantomime` 0.6.1 (MIT License)
- `stringcase` 1.2.0 (MIT License)
- `phonenumbers` 8.13.50 (Apache License 2.0)
- `python-stdnum` 1.20 (LGPL-2.1-or-later)
- `rdflib` 7.0.0 (BSD 3-Clause License)
- `networkx` 3.2.1 (BSD 3-Clause License)
- `orjson` 3.13.0 (Apache License 2.0 / MIT License)
- `SQLAlchemy` 2.1.10 (MIT License)
- `jellyfish` 1.3.0 (BSD 2-Clause License)
- `text-unidecode` 1.3 (Artistic License 1.0)
- `Babel` 2.16.0 (BSD 3-Clause License)

---

## 18. Registry & Statutory Reference Data Sources

- **MCA Company Master Data (data.gov.in / Ministry of Corporate Affairs, India):** Government Open Data Licence - India (NDSAP).
- **GLEIF Level 1 & Level 2 Golden Copy:** Creative Commons Zero (CC0 1.0 Universal).
- **Open Ownership BODS Bulk:** Open-licensed beneficial ownership datasets only (e.g., OGL-UK, CC0, CC-BY-4.0); non-open datasets are excluded.
- **US SEC EDGAR Public Filings:** Public domain / SEC Fair Access (`data.sec.gov`).
- **SEBI Enforcement Orders & NSE/BSE Regulation 31:** Public Indian regulatory disclosures (NSE/BSE via manual check & admin import).
