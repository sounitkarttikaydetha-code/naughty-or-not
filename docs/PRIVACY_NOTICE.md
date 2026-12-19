# Privacy Notice: Registry Corroboration & Sanctions Screening (Niti)

## 1. Scope
This notice describes how Niti (previously Clearance Check) handles entity and personal data when performing sanctions screening and corporate ownership corroboration.

## 2. Categories of Data Processed
- **Indian Statutory Corporate Data (MCA Company Master Data, NSE/BSE Reg 31, SEBI Enforcement Orders):** Public statutory corporate disclosures published under Indian law (e.g., Companies Act, 2013; SEBI Regulations).
- **Legal Entity Identifiers (GLEIF Level 1 / Level 2):** Public corporate reference data published under CC0.
- **Foreign Beneficial Ownership & Regulatory Filings (Open Ownership BODS / UK PSC, US SEC EDGAR Schedule 13D/13G):** Contains natural-person beneficial owner names, partial dates of birth (month/year), nationality, and ownership/control stakes.

## 3. Data Minimisation & Retention
- Only fields strictly necessary for ownership corroboration (owner name, entity link, ownership/control percentage, country/jurisdiction, and dataset provenance) are stored in the local FollowTheMoney statement store.
- Full-text non-essential foreign personal attributes are not fetched or retained outside active corroboration checks.
- Local caches and audit logs are retained under the organisation's compliance retention schedule and purged when superseded or expired.

## 4. Legal Basis (DPDP Act, 2023)
- Processing of foreign registry personal data under the Digital Personal Data Protection Act, 2023 (DPDP): **to be confirmed by Legal/Privacy** (e.g., compliance with legal obligations / legitimate compliance screening purpose).
