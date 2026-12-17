# Arusta Development

A workforce system for shift teams and head office: schedules, anti-cheat clock-in, leave, claims,
approvals, the employee lifecycle and payroll-ready reports. Standalone, with its own database.

| Folder | What | Hosting |
| --- | --- | --- |
| `site/` | Pitch website presenting the features (screens use sample data) | GitHub Pages, via `.github/workflows/deploy-site.yml` |
| `app/` | The working system: web admin + installable staff phone app (coming next) | Vercel + Supabase (free tiers, for testing) |

## Pitch site

```bash
cd site
npm install
npm run dev      # http://localhost:5176
```

"Request a demo" opens WhatsApp; the number is `WHATSAPP` at the top of `site/src/main.ts`.
Every push that changes `site/` republishes it to the `gh-pages` branch.
GitHub Pages on a free account needs the repository to be public.
