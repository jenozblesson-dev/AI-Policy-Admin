# Credits

Fernhaven Wealth is a made-up company. Its people, clients, limits and internal steps are made up. The UK rules in the documents were checked against the public sources below on 24 December 2026 and written in our own words.

Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).

| Source | Used in document | Licence |
|---|---|---|
| [HMRC: pension schemes rates](https://www.gov.uk/government/publications/rates-and-allowances-pension-schemes/pension-schemes-rates) | 05 | Open Government Licence v3.0 |
| [GOV.UK: how you can take your pension](https://www.gov.uk/personal-pensions-your-rights/how-you-can-take-pension) | 05 | Open Government Licence v3.0 |
| [GOV.UK: annual allowance](https://www.gov.uk/tax-on-your-private-pension/annual-allowance) | 05 | Open Government Licence v3.0 |
| [GOV.UK: pension tax relief](https://www.gov.uk/tax-on-your-private-pension/pension-tax-relief) | 05 | Open Government Licence v3.0 |
| [HMRC Pensions Tax Manual, PTM062100: pension age](https://www.gov.uk/hmrc-internal-manuals/pensions-tax-manual/ptm062100) | 05 | Open Government Licence v3.0 |
| [HMRC: who can invest in an ISA](https://www.gov.uk/guidance/who-can-invest-in-an-isa-if-youre-an-isa-manager) | 06, 09 | Open Government Licence v3.0 |
| [HMRC: information needed for an ISA application](https://www.gov.uk/guidance/information-you-need-from-investors-when-they-apply-for-an-isa) | 06 | Open Government Licence v3.0 |
| [HMRC: cash ISA limit from 6 April 2027](https://www.gov.uk/government/publications/reduction-in-the-cash-individual-savings-account-isa-limit/cash-individual-savings-account-isa-limit-reduction) | 06 | Open Government Licence v3.0 |
| [FCA Handbook, DISP 1.6: complaints](https://handbook.fca.org.uk/handbook/disp1/disp1s6) | 13 | Handbook text, adapted under the Open Government Licence v3.0 |
| [HMRC: money laundering responsibilities](https://www.gov.uk/guidance/money-laundering-regulations-your-responsibilities) | 16, 26 | Open Government Licence v3.0 |
| [HMRC anti-money laundering guidance: reporting](https://www.gov.uk/hmrc-internal-manuals/anti-money-laundering-guidance-for-supervised-businesses/amlg11100) | 16 | Open Government Licence v3.0 |
| [HMRC anti-money laundering guidance: records](https://www.gov.uk/hmrc-internal-manuals/anti-money-laundering-guidance-for-supervised-businesses/amlg11700) | 16 | Open Government Licence v3.0 |
| [Money Laundering Regulations 2017](https://www.legislation.gov.uk/uksi/2017/692/pdfs/uksi_20170692_en.pdf) | 10, 16 | Open Government Licence v3.0 |
| [HMRC anti-money laundering guidance: simplified due diligence](https://www.gov.uk/hmrc-internal-manuals/anti-money-laundering-guidance-for-supervised-businesses/amlg11500) | 10, 16 | Open Government Licence v3.0 |
| [HMRC handbook: simplified due diligence](https://www.gov.uk/hmrc-internal-manuals/economic-crime-supervision-handbook/ecsh33345) | 10, 16 | Open Government Licence v3.0 |
| [Money Laundering Regulations 2017, regulation 35: PEPs](https://www.legislation.gov.uk/en/uksi/2017/692/regulation/35/2024-01-10) | 16, 17 | Open Government Licence v3.0 |

## Facts only

These sources were used to check facts. No text was copied from them.

- [Financial Ombudsman Service: resolving a complaint](https://financial-ombudsman.org.uk/businesses/resolving-complaint), used in document 13
- [JMLSG guidance, Part I, July 2020](https://www.jmlsg.org.uk/wp-content/uploads/2020/07/JMLSG-Guidance_Part-I_-July-2020.pdf), used for the MLRO role in document 16
- [Isle of Man AML Code 2019](https://www.gov.im/media/470621/anti-moneylaunderingandcounteringthefinancingofterrorismcode2019.pdf), used to compare the acceptable client idea in document 16
- [FCA guidance on PEPs, FG25/3](https://www.fca.org.uk/publication/finalised-guidance/fg25-3.pdf), used in documents 16 and 17
- FATF public lists of 30 October 2026, used in document 17 and the client records

## Software we reuse

The AML reviews start from parts of the [KYC assistant by 2ineddine](https://github.com/2ineddine/kyc-document-agent), version e66f0b9. Its licence:

```
MIT License

Copyright (c) 2026 2ineddine

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## The model

The app uses Google's `gemma4:e4b` model, under the Apache 2.0 licence: https://ollama.com/library/gemma4:e4b

RapidOCR reads scans a second time, also under the Apache 2.0 licence: https://github.com/RapidAI/RapidOCR
