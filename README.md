# AI Policy Admin

**A policy admin system for a pensions and investments company. An AI model reads clients' requests and prepares anti-money laundering (AML) reviews. Fixed rules do every sum, and a person approves every payment.**

Part of [my portfolio](https://jenozblesson-dev.github.io/#policy-admin) of AML and AI projects.

![The home page of the team leader, with the first thing to do at the top](screenshots/home-page.png)

> This is a personal project. The company, Fernhaven Wealth, and its staff, clients and papers are made up. The AI makes mistakes, so check what it prepares. It is not financial or legal advice.

## The problem

When a client asks for money, staff read the message, look up the account, work out the tax and the date, and check a list of rules. A small slip can pay the wrong amount, or pay somebody who should not be paid. The checks against money laundering take even longer, because someone has to compare every paper with the client's record.

This system keeps the accounts in one place. The AI does the reading, the program does the sums and the checks, and staff decide.

## What it does

- **Holds the accounts:** units, prices, charges and every movement of money, with a "Why?" beside each figure.
- **Reads requests** from a phone note, an email or a letter, and shows the words that it used.
- **Checks each request** with 10 fixed checks, such as "The account holds enough" and "The bank account is the client's own".
- **Finds possible mistakes,** such as the same charge taken twice, and prepares the correction.
- **Prepares AML reviews.** It reads the client's papers, compares names with the sanctions list, works out the risk rating and shows the evidence for each finding.

<img src="how-it-works.png" width="760" alt="Flow chart: a request arrives, the AI model reads it, fixed rules do the sums and 10 checks, a person approves it, and the payment is made. AML reviews can stop a client's payments">

**What a person decides:** every payment, who the client is, every correction, and every AML review with a doubt. Only clean, low-risk AML reviews are approved automatically, when 7 fixed conditions are met.

## See it work

**A request, from the client's words to the payment**

![A request with the client's words, what the AI read, the figures and the next step](screenshots/request.png)

**An AML review, with the problem first**

![An AML review that found a possible match on the sanctions list](screenshots/aml-review.png)

## Results

These are practice runs with made-up data. The AI read 15 of 30 practice requests correctly at first, and all 30 after corrections to the program. All 40 practice sums, which fixed rules work out, were right. In the AML reviews of 34 practice clients, every check was right, and no client was approved by mistake. The AI also tried to explain figures in its own words, but only 12 and 6 of 20 answers were right in two runs, so that part is switched off.

## Limitations

- **It can misread a request.** That is why it shows the client's words beside what it read.
- **The results are for the practice cases that were used while building.** New cases can go worse.
- **It uses a small AI model,** so that it fits on a laptop. In our tests, reading a request took between 8 and 21 seconds, and an AML review often took about 40 seconds and sometimes more than a minute.
- **The CRM, the client portal and the payments app are not in this copy.** Made-up client records take their place, and a person marks a payment as sent.
- **It is a demo on one computer.** No real money moves, no real message is sent, and "today" is always 4 January 2027.

## At a glance

| | |
| --- | --- |
| **Type** | Policy admin system with an AI model for reading requests and preparing AML reviews |
| **AI model** | Google's Gemma 4 (`gemma4:e4b`), an open model |
| **Second reader for scans** | RapidOCR |
| **Built with** | Python, FastAPI, SQLite and plain web pages |
| **Runs on** | A Windows laptop, with Ollama. No paid service, and no internet after the first download |

## Part of one company

This app is one of six for the same made-up company, Fernhaven Wealth. Five of them pass news to each other, with the CRM in the middle.

![The apps in order: a new client applies in the CRM, Policy admin opens the account, Payments matches the money, the client signs in to the Client portal, the Complaints agent handles a complaint, and the CRM shows the news from all of them](screenshots/apps-together.png)

When a client asks to take money out in the portal, Policy admin handles the request and Payments sends the money.

All five run together on my laptop. This download runs on its own, and practice data takes the place of the other apps.

## My other projects

| Project | What it does |
| --- | --- |
| [Company assistant](https://github.com/jenozblesson-dev/AI-RAG-Assistant) | Answers staff questions from the company's documents, and shows the source |
| [CRM](https://github.com/jenozblesson-dev/AI-CRM) | Keeps one record for each client, reads papers and takes on new clients |
| [Payments](https://github.com/jenozblesson-dev/AI-Payments) | Matches money that arrives, and sends money out |
| [Client portal](https://github.com/jenozblesson-dev/AI-Client-Portal) | Clients see their account and send requests |
| [Complaints agent](https://github.com/jenozblesson-dev/AI-Complaints-Agent) | Logs complaints, tracks deadlines and prepares the reply |
| [UK AML language model](https://github.com/jenozblesson-dev/AI-UK-AML) | A small language model about UK money laundering rules, trained from scratch. A separate project |

## Run it on your own computer

You need Windows, Python 3.13 and [Ollama](https://ollama.com/).

1. Download this repository.
2. Get the AI model: `ollama pull gemma4:e4b`. This is a download of several gigabytes.
3. In the folder `App/Programs`, run `python -m venv .venv` and then `.venv\Scripts\pip install -r requirements.txt`.
4. Double-click `Start policy admin.bat`. On the first start, one button creates the made-up accounts and shows their passwords once.
5. Sign in as `service`, open "Requests" and then "New request". Choose "Phone" and paste: `priya nambiar rang, passed security. wants 2500 from the ISA to usual acct, no rush`
6. Press "Let the AI fill it in". Confirm the client, approve the request as `teamleader`, and mark the payment as sent as `payments`.

To see an AML review, sign in as `mlro`, open "AML reviews" and then "Find a client", choose FW1006 and press "Start review". The black window may repeat the line "incorrect startxref pointer(1)" while it reads the papers. The review still works.

## Sources and licence

Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/). The AML reviews reuse parts of the [KYC assistant by 2ineddine](https://github.com/2ineddine/kyc-document-agent), under the MIT licence. The full list of sources and licences is in `App/Shared/CREDITS.md`. Gemma 4 is used under the Apache 2.0 licence, and is not part of this repository.
