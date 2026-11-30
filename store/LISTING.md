# Publishing Ezri to the Chrome Web Store (and Edge Add-ons)

Everything to paste or upload is here. Steps that are yours (account, payment, submit) are marked **you**.

## 0. Before the first submission

1. **you** Create the developer account: https://chrome.google.com/webstore/devconsole. One-time registration fee
   (US$5 when written), for the life of the account. The account's email can't be changed later: pick the one
   you want reviewers' emails on. New accounts can publish 2 extensions.
2. The privacy policy is published by the Pages workflow at https://samguercho.github.io/job-search-tracker/privacy.html:
   paste that address in the Privacy tab.
3. Build the package: `store/build.sh` → `store/dist/ezri-extension-<version>.zip`.

## 1. Package tab

Upload `store/dist/ezri-extension-<version>.zip`.

## 2. Store listing tab

**Name** (from the manifest): Ezri

**Summary** (from the manifest, max 132): Your job search coach on the page you're on: match score, CV fixes, the
application, a tailored CV and the form filled.

**Category**: Productivity → Workflow & planning management (or Tools)

**Language**: English

**Description** (one line per paragraph: paste as is):

```
Ezri is your job search coach. This extension brings it to the job posting you are reading.

• See if you already track it: the Ezri icon marks jobs you've added and pages of companies you've applied to, with the status, the next interview and your latest CV.
• Your match score, before you write anything: how much of the job's requirements your CV already covers, what it says with other words (an applicant tracking system may miss them), and the real gaps.
• Fix your CV for the job: tick what you really have, Ezri rewrites the right achievement with the job's word and saves the wording you choose.
• Learn about the company: on its website, save what it does, its size, funding and values. Your interview prep uses it.
• Fill the application form: your details, the CV made for this job, and drafts for the open questions ("Why us?"). You review and press Submit yourself: Ezri never sends anything.
• Applications marked as sent: when a job site says "thank you for applying", Ezri marks it Applied (if you turn it on).
• One click to apply ready: "Add & make my CV" saves the application (company, position, location, work model, salary, the job description and its link) and builds a one-page CV tailored to the job. Then "Download CV".

The extension reads a page only when you click "Read this page", on sites you allow. It talks only to your own Ezri server (Ezri runs on your computer or your own server): the developer receives none of your data.

Requires an Ezri server: https://github.com/SamGuercho/job-search-tracker
```

**Graphic assets**

| Asset | File |
|---|---|
| Store icon (128×128, 96 px artwork + transparent padding) | `store/store-icon-128.png` |
| Screenshot 1: match score | `store/screenshot-1-match-score.png` |
| Screenshot 2: application saved, CV ready | `store/screenshot-2-add-and-download.png` |
| Screenshot 3: a job you already track | `store/screenshot-3-already-tracked.png` |
| Small promo tile (440×280) | `store/promo-small-440x280.png` |

Screenshots are 1280×800, made from the real panel on a demo server with fictional companies
(`*.example` sites, the example master CV).

**Homepage / support URL**: https://github.com/SamGuercho/job-search-tracker (issues for support)

## 3. Privacy practices tab

**Single purpose**:

```
Helps you apply to jobs with your own Ezri server: on the job page you are viewing, it shows whether you already
track it and how well your CV matches it, creates the application with a tailored CV, fills the application form for
you to review, and marks the application Applied once the job site confirms it was sent.
```

**Permission justifications**:

| Permission | Justification |
|---|---|
| `sidePanel` | The extension's whole interface is a side panel next to the job page. |
| `storage` | Keeps one setting: the address of the user's own Ezri server. |
| `tabs` | Reads the active tab's address to show on the icon whether the user already tracks that job or company, and to know which page the panel is about. |
| `scripting` | When the user clicks "Read this page" or "Fill this form", reads the active tab (on a site the user allowed) to measure the match, create the application, or fill the form's fields for the user to review (never submitted). If the user turns on "Mark applications Applied when sent", a small script on the job sites they allowed looks for the "thank you for applying" message. |
| `downloads` | Saves the tailored CV (PDF) when the user clicks "Download CV". |
| Host permissions (optional, asked at run time) | The user's own Ezri server address (asked when connecting); each site the user chooses to read or whose form they ask to fill (asked the first time on that site); and, only if the user turns on "Mark applications Applied when sent", the job application sites listed in that prompt. No site is accessed without the user's consent. |

**Are you using remote code?** No, I am not using remote code. (All scripts are in the package; the extension
only exchanges JSON with the user's own server.)

**Data usage**, what is collected (sent to the user's own Ezri server only):
- ☑ **Web history**: the address of the tab, to check whether it is a tracked job or company.
- ☑ **Website content**: the text, title and address of a page, only when the user asks.
- ☑ **Personally identifiable information** (from 0.3.0): the user's name, email, phone and links, read from their own
  Ezri server and written into an application form when they click "Fill this form".
- ☐ everything else (health, financial, authentication, personal communications, location, user activity).

Certify all three: not sold or transferred to third parties (outside the approved use cases), not used for
purposes unrelated to the single purpose, not used for creditworthiness or lending.

**Privacy policy URL**: https://samguercho.github.io/job-search-tracker/privacy.html

## 4. Distribution tab

- **Visibility: Unlisted.** No listing in search; anyone with the item's link can install it. Switch to Public
  later if you want.
- Regions: All regions.

## 5. Submit

**you** Submit for review. The docs say most reviews take a few days, sometimes up to a few weeks (new accounts and
`tabs` / `downloads` permissions get a closer look). Turn on email notifications for "published" on the Account
page. After approval you have 30 days to publish if you chose deferred publishing.

Then share the item's link: Add to Chrome → installed, and it updates itself on each new version.

## Updating

1. Bump `"version"` in `extension/manifest.json` (each upload needs a higher version).
2. `store/build.sh`, upload the new zip in the Package tab, submit.

## Edge Add-ons (optional, free)

Edge can already install from the Chrome Web Store (it offers "Allow extensions from other stores"). For a native
Edge listing: https://partner.microsoft.com/dashboard/microsoftedge, free account, same zip, same texts,
screenshots and privacy answers.

## Publishing the privacy policy

`site/` is a small static site (index + privacy). Any static host works, for example:
- **GitHub Pages**: Pages publishes a branch's `/` or `/docs` folder only, so `site/` needs a small workflow
  (actions/upload-pages-artifact + actions/deploy-pages), then Settings → Pages → Source: GitHub Actions.
  Address: https://samguercho.github.io/job-search-tracker/privacy.html
- **Vercel**: import the repository, root directory `site`, no build command.
