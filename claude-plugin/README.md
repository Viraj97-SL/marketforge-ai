# MarketForge for Claude

Ask Claude about the UK AI job market and get real figures, counted from job adverts that [MarketForge AI](https://www.marketforge.digital) collects twice a week. Every reply comes with its period and sample size. When there is too little data, it says so and gives no number.

No account or key is needed.

## Add it to Claude

In Claude on the web or desktop, open **Settings → Connectors → Add custom connector** and enter:

```
https://marketforge-backend.up.railway.app/mcp
```

Menu names can differ by plan and version.

## Add it to Claude Code

The plugin has the connector and two skills:

```
/plugin marketplace add Viraj97-SL/marketforge-ai
/plugin install marketforge@marketforge
```

Or add only the connector:

```bash
claude mcp add --transport http marketforge https://marketforge-backend.up.railway.app/mcp
```

## Try

- What does the UK market look like for MLOps engineers?
- I know Python, SQL and Docker. What should I learn next to become a data engineer in the UK?
- Find current AI engineer jobs in Manchester that offer visa sponsorship.

## Tools

| Tool | Answers |
| --- | --- |
| `market_overview` | Adverts this week, work model, visa sponsorship |
| `top_skills` | Most requested skills, by role and period |
| `skill_trends` | Rising and falling skills, or "not comparable yet" |
| `salary_range` | Advertised pay by role, level, city and work model |
| `hiring_places` | The ten cities with the most adverts |
| `search_jobs` | Current adverts by role, city, skill and level, with links |
| `skill_gap` | The most requested skills missing from a list |

## Skills

- **uk-ai-market-brief** writes a one-page brief for a role.
- **uk-ai-skill-plan** compares your skills with demand and plans what to learn.

## What it installs, and what it uses

The plugin is text: one address and two instruction files. It holds no code that runs on your computer, and no key or password.

The tools run on the MarketForge server, not on your computer. They can only read figures and adverts that the website shows too. Your own Claude plan pays for the model.

The server is shared, so it limits requests per address and answers only a few at a time. When it is busy, Claude says so: wait a moment and ask again.

## Privacy

The tools only read. They take no CV and store nothing you type. With the skill plan, your CV stays in your chat and only skill names are sent. The server counts requests per address to limit overload.

## Limits of the data

- It covers the job boards and company sites that MarketForge collects, not every UK job.
- Pay comes only from adverts that state it.
- Weeks before 11 January 2027 are not compared, because job sources were added in December 2026.

## Source

The server is in [`src/marketforge/market_mcp`](../src/marketforge/market_mcp).
