# ai-rank

See where AI ranks your brand: who ChatGPT, Gemini and Google AI Mode recommend in your category, what they search for before answering, and which "best of" lists they read.

This is the tool behind my AI citation experiments (300 "best CRM" answers, the DR 31 listicle test). One Python file (3.9+), no dependencies. Works on its own or as a Claude Code skill.

Think of it as *share of shelf* for AI answers: when a buyer asks "what's the best X?", only 5 to 7 brands make the list.

## What you get

- **Share of voice:** how often each brand is named, how often it's named first, and its average position.
- **The hidden searches:** the Google queries ChatGPT runs before it answers. Most of them already contain brand names, and those brands take the top spots.
- **The lists the AI leans on:** every "best X" page it cited or read, how often, and whether you're on it.
- **Per engine:** where you show up and where you don't.

## Quick start

```sh
git clone https://github.com/Outrank-SAS/ai-rank && cd ai-rank
npx seoforagent init        # creates and saves one key (activate it from $10, about 500 answers)
python3 airank.py run --prompts examples/crm-prompts.txt --repeat 3 --out runs/crm   # 6 prompts x 3 engines x 3 = 54 answers, about $1.08
python3 airank.py report --run runs/crm --brand Attio --domain attio.com \
  --competitors "HubSpot,Pipedrive,Salesforce,Zoho" --check-lists
```

The report is saved to `runs/crm/report.md` (and `report.json`).

### As a Claude Code skill

```sh
git clone https://github.com/Outrank-SAS/ai-rank ~/.claude/skills/ai-rank
```

Then ask Claude: *"Does ChatGPT recommend us? We're Attio, a CRM for startups."* It writes the buyer questions, runs them and explains the report.

## Backends

| | SEOforAgent (default) | DataForSEO |
|---|---|---|
| Engines | ChatGPT app, Gemini app, Google AI Mode (+ Perplexity, Claude, ChatGPT/Gemini API) | ChatGPT app, Gemini app, Google AI Mode |
| Hidden searches + pages read | yes (ChatGPT) | yes (ChatGPT) |
| Repeat runs | yes, `--repeat` up to 5 | yes |
| Setup | `npx seoforagent init`, one key | DataForSEO account + API login |
| Cost | $0.02 per answer (apps), $0.08 (API engines) | about $0.004 per answer, plus their minimum top-up |

SEOforAgent is the default. Prefer your own DataForSEO account? `--provider dataforseo` (or `AIRANK_PROVIDER=dataforseo`) with `DATAFORSEO_LOGIN` and `DATAFORSEO_PASSWORD` set. Same report either way.

The SEOforAgent key is read from `SEOFORAGENT_API_KEY`, or from `~/.config/seoforagent/key` (where `init` saves it).

## Tips

- **Ask like a buyer.** "Best CRM for a 5-person startup", not "Is Attio good?".
- **Use `--repeat 3` or more.** The same question gets different answers, so one run tells you little.
- **Start with the lists marked "no".** The AI reads them and you're not on them. Getting added there moves answers more than anything on your own site.

## How it works

`run` sends every prompt to every engine (`--repeat` times) and saves the answer, the cited sources, the pages read and the searches to `answers.jsonl`. `report` finds brand names in each answer (in order), counts sources and searches, picks out list-style pages by their titles, and with `--check-lists` opens each list to see if your brand is on it.

Brand matching is a simple whole-word match, so pick names as they appear in answers ("HubSpot", not "HubSpot CRM").

## License

MIT
