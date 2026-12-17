# News & Opportunity Dashboard

Live page: https://sakib-nextgenproduction.github.io/news-opportunity-dashboard/

Fully automated daily refresh for a UK e-learning group: AI, IT and e-learning news, 16-brand course and blog catalogue, keyword opportunities and a downloadable blog-cluster workbook per suggestion.

- `collector/` + `.github/workflows/collect.yml`: GitHub Actions job (05:45 UTC) that fetches feeds, sitemaps, page checks and Google Trends into `collector-data/`.
- `pipeline/`: build scripts run by the 07:00 UK Claude scheduled task (see RUNBOOK.md).
- `data/`: editorial inputs (news annotations, opportunities, demand signals).
- `index.html`: the published page (self-contained).
