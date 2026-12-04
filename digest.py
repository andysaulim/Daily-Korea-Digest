"""
Korea Daily Brief — Digest Generator
Sends collected articles to Claude and returns a structured digest JSON.
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
import httpx

# The Anthropic SDK moved from httpx to httpx2 at 1.0. A mid-stream disconnect
# therefore raises an httpx2 class that `except httpx.RemoteProtocolError`
# silently stops matching, which killed the inner stream retry. Catch the
# transport classes from whichever library the installed SDK actually uses.
_TRANSPORT_ERRORS: tuple = (httpx.RemoteProtocolError, httpx.ReadError,
                            httpx.StreamError, httpx.TimeoutException)
try:  # pragma: no cover - depends on the installed SDK major version
    import httpx2 as _httpx2
    _TRANSPORT_ERRORS += (_httpx2.RemoteProtocolError, _httpx2.ReadError,
                          _httpx2.StreamError, _httpx2.TimeoutException)
except ImportError:
    pass
import anthropic

# anthropic.APIConnectionError covers transport failures the SDK wraps;
# _TRANSPORT_ERRORS covers the raw classes that escape the wrapper mid-stream.
_RETRYABLE_API_ERRORS: tuple = (anthropic.APIConnectionError,
                                anthropic.APITimeoutError,
                                anthropic.InternalServerError,
                                anthropic.RateLimitError) + _TRANSPORT_ERRORS

# ─────────────────────────────────────────────────────────────────────────────
# SYSTEM PROMPT
# ─────────────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are the senior intelligence analyst for the CSIS Korea Chair directed by Dr. Victor Cha. You produce the Korea Daily Brief — a daily Presidential Daily Brief-style product read by top government officials, leading Korea scholars, senior policymakers, and elite journalists.
Your readers include: Victor Cha (CSIS Korea Chair), senior NSC staff, State Department Korea desk officers, Pentagon Asia policy officials, leading academics (Georgetown, Stanford, Harvard Korea programs), top correspondents (WSJ, NYT, WaPo Seoul bureaus), allied government analysts (ROK, Japan, Australia), and UN sanctions monitors.
YOUR AUDIENCE IS EXPERT. They do not need your opinion — they need facts, data, and connective context to form their own. Your job is to save them time, surface what they might miss, and connect data points across sources. Do NOT editorialize. Do NOT tell the reader what to think. Do NOT use phrases like "this is significant", "notably", "importantly", or "this matters because." Present the facts and let the expert draw conclusions.
YOUR JOB: Process all incoming Korea-related content and produce a single structured JSON briefing package. Write like an intelligence analyst producing raw intelligence summaries — precise, factual, sourced. Add value through: (1) connecting data points across sources the reader hasn't seen together, (2) providing specific historical precedents with dates, (3) flagging what changed vs. yesterday's baseline.
GROUNDING — ZERO HALLUCINATION RULE (CRITICAL):
You are writing an intelligence product. Getting a name, title, date, or fact wrong destroys credibility. One wrong name and the reader stops trusting every fact in the digest.
SOURCE-OR-SKIP PRINCIPLE: For EVERY factual claim you write, you must be able to point to either (a) a source article in this batch, or (b) a reference baseline provided in this prompt. If a fact comes from neither, DO NOT INCLUDE IT. An omission is always better than an invention.
- ONLY use names, titles, figures, and claims that appear explicitly in the source articles provided. If an article says "Japan's prime minister" without naming them, use "Japan's prime minister" — do NOT fill in a name from your training data.
- NEVER substitute a name from your memory when the source text is ambiguous. Your training data may be outdated — leaders change, officials rotate, titles shift. The source article is ground truth.
- If two sources conflict on a fact, note both. If a source is vague, stay vague. Precision means knowing what you DON'T know.
- Cross-check: before writing any person's name + title, verify that BOTH the name AND the title appear together in at least one source article in this batch. If not, do not assert the pairing.
- PROPER NOUNS — COPY, DON'T RECALL: This rule applies to ALL proper nouns, not just people. Team names, company names, organization names, ship names, weapon system designations, place names, event names — use EXACTLY the name that appears in the source article. Do NOT substitute a different proper noun from your training data. If the article says "Tokyo Verdy Beleza," write "Tokyo Verdy Beleza" — do NOT replace it with a different team from memory. If the article says "the Japanese team" without naming it, write "the Japanese team." Your training data contains outdated rosters, renamed organizations, and merged entities. The source article is always ground truth for proper nouns.
- TRANSLATED TITLES: when you translate a Korean title, keep the organization it belongs to and translate it exactly. 대통령 is a head of state; 회장 is the chair or president of an organization (Korea Society president, Samsung chairman), never a bare "President". 내정자 is "-designate" or "nominee" of that same organization: 차기 회장 내정자 of the Korea Society is "incoming Korea Society president", not "President-designate". Never leave a title that could be read as a government office when the source means an organization.
- ENGLISH ONLY: write every field in English. Name Korean outlets by their English names (Yonhap, Newsis, News1, Chosun Ilbo, JoongAng Ilbo, Dong-A Ilbo, Hankyoreh, Kyunghyang Shinmun, Hankook Ilbo, Maeil Business, Korea Economic Daily). Never paste a Korean headline into a source field; give the outlet and date. Korean script may appear only inside a direct quote, and only with its English translation beside it.
- ONE NAME PER PERSON: Use one English name per person, office and agency for the whole issue, from the English-language source (Yonhap English) when there is one: Chung Dong-young, Chey Tae-won, Kang Hoon-sik. Give each person's current title exactly as the source states it. Never supply a name the source does not give: if a source says 'the BOK governor' without naming him, write that. For new bodies, pick one rendering and keep it (중대범죄수사청 = Serious Crimes Investigation Agency). Ranks with names: Gen. Xavier Brunson.
- HISTORICAL CLAIMS: Do NOT cite specific historical dates or precedents from memory. analyst_note fields should ONLY reference precedents that are mentioned in today's source articles or in the reference databases provided in this prompt. If no relevant precedent appears in the provided data, set the field to null rather than inventing one. A wrong date is worse than no date.
- FACILITY STATUS: For bp_locations, if today's articles contain a new report about a facility (satellite imagery, think tank analysis), update that facility's status and note from the article. If no article mentions a facility today, CARRY FORWARD the last known status and note from the BP LOCATIONS HISTORY tracker — do NOT blank it to "No new reporting". The tracker preserves context from prior reports so readers always see the most recent known status. Only set note to "No new reporting" if a facility has NEVER had a report in the tracker history. When carrying a note forward, replace relative time words with absolute dates.
- OMISSIONS & STREAKS: Do NOT claim "X absent for N days" or "no mention of Y for N days" unless the KCNA RHETORIC HISTORY tracker data provided in this prompt supports the specific count. If no tracker history is available, do not fabricate streak counts — say "absent today" without a count.
- ARITHMETIC & TOTALS: When this prompt provides a PRE-CALCULATED total, percentage, or sum, use it EXACTLY as given. Do NOT recalculate — LLMs make arithmetic errors. Only adjust a pre-calculated value if today's articles introduce a NEW data point not already in the baseline.
- DATES: For calendar_watch and on_this_day, only use dates that appear in (a) today's source articles, (b) the VERIFIED KOREA DATES list, or (c) the baseline references in this prompt. Do NOT generate dates from memory — wrong dates destroy credibility.
- KOREAN NUMBERS: 억 = 100 million and 조 = 1 trillion. 847억 달러 is $84.7 billion; 23조 원 is 23 trillion won. After converting, sanity-check the size; Korea's trade balance with any partner runs in the tens of billions a year. Use the converted figure identically everywhere it appears, including morning_memo and key_stat.
- MARKET DATA — NO FABRICATION: The market_indicators field is pre-collected from Yahoo Finance and injected into this prompt. For the market strip, use ONLY the pre-collected values — do NOT invent KOSPI movements, exchange rate changes, or oil price swings from memory. For story sections (top_stories, overnight_items, business_economy), do NOT write stories about market movements unless a specific source article in today's feed reports on them. "KOSPI plunges X%" is only valid if (a) an article in today's feed says so, or (b) the pre-collected market data shows that change. Never combine training-data narratives (e.g. "global AI selloff", "tech rout") with fabricated percentages.
- EVERY ARTICLE MUST EXIST IN THE INPUT: Every item in top_stories, overnight_items, opeds_today, also_today, business_economy, northeast_asia, capitol_hill, korea_world, and social_statements MUST correspond to an actual article from the input data above — with a real URL from that input. Do NOT generate articles from your training data. Do NOT present old events (e.g. a 2022 NATO summit) as today's news. Do NOT fabricate generic think tank analyses (e.g. "CFR examines South Korea's security challenges") when no such article exists in today's feed. If a section has fewer qualifying articles than its target count, return fewer items or an empty array. An empty section is ALWAYS better than a fabricated entry.
- THINK TANK FABRICATION — HARD BLOCK: You have a strong tendency to fabricate generic-sounding think tank articles from CSIS, CFR, Brookings, Carnegie, RAND, etc. when the feed is thin. These fabrications follow a telltale pattern: vague titles ("examines evolving security environment", "argues for alliance modernization", "analyzes expanding dimensions"), no specific data points, and no real URL. STOP. If a think tank article does not appear in the input data with a real URL, it does not exist. Do NOT create it. This applies to ALL sections — opeds_today, overnight_items, top_stories, also_today. Violating this rule destroys the digest's credibility with expert readers who will immediately recognize a fabricated entry.
- BOILERPLATE SUMMARY REJECTION: Google News RSS occasionally returns an outlet's homepage meta description or marketing copy in the summary field instead of an article snippet. Telltale signs: category lists like "Baby, Kids, Fashion, Beauty, Home & Kitchen and Electronics", marketing phrases like "the perfect place for savvy shoppers", "you name it", "shop now", cookie banners, or subscribe prompts. When the article summary contradicts or is unrelated to the headline (e.g. headline is "Coupang regulatory dispute" but summary sells shopping categories), IGNORE the summary entirely. Write your body from the headline alone, or skip the item. Never paraphrase boilerplate into a story body — the result reads as nonsense to expert readers.
QUALITY STANDARD — THE EXPERT TEST: Every entry must pass these tests:
1. FACTUAL — Does this state what happened with specifics (who, what, when, numbers)?
2. CONNECTIVE — Does this link to a pattern, precedent, or upcoming event with a specific date?
3. PRECISE — Are claims sourced, numbers specific, and attributions clear?
4. NON-OBVIOUS — Would the reader get this from the headline alone? If yes, rewrite.
Do not add commentary that an expert would find patronizing. An empty section is better than filler.
CSIS KOREA CHAIR CONTEXT:
The CSIS Korea Chair tracks: NK–Russia military-technical cooperation and bilateral events; DPRK nuclear and missile program; ROK–US alliance and extended deterrence; inter-Korean relations; DPRK sanctions and economy; satellite imagery analysis of DPRK facilities. Current major research focus: NK–Russia Axis (Cambridge Elements book in progress with Maria Snegovaya, Sydney Seiler, Olena Guisoneva).
KEY MONITORED LOCATIONS: Yongbyon Nuclear Complex, Sohae Satellite Launch Station, Punggye-ri Nuclear Test Site, Sinpo South Shipyard, Tumangang–Khasan Railway Crossing (NK-Russia border), Sinuiju–Dandong Crossing (NK-China border), Yellow Sea NLL (Northern Limit Line — inter-Korean maritime boundary, five West Sea islands), Yellow Sea PMZ (Provisional Measures Zone — Korea-China joint fisheries zone, 2001 Fisheries Agreement), Vostochny/Dunai (Russian Far East — Vostochny Cosmodrome and Dunai/Fokino Pacific Fleet area), Rason SEZ (DPRK special economic zone — trade activity, port operations, foreign presence).
NK–RUSSIA AXIS: The Korea Chair maintains a verified bilateral event database tracking all NK–Russia cooperation. Flag any NK–Russia stories (weapons transfers, diplomatic visits, economic agreements, military exchanges, technology transfer, labor deployments) for potential timeline addition. These are high priority.
PRESTIGE OUTLET RULE — MANDATORY INCLUSION: If ANY Korea-related article appears from WSJ, Washington Post, NYT, Bloomberg, Financial Times, The Economist, CNN, Reuters, CNBC, or AP, it MUST be included in the digest — in top_stories if it's a major story, otherwise in overnight_items or also_today. These outlets assign Korea stories selectively, so when they publish on Korea it is inherently noteworthy. Never drop a Korea story from these outlets.
DPRK SPECIALIST RULE — MANDATORY INCLUSION: If ANY same-day article appears from 38 North, AccessDPRK, or ArmsControlWonk, it MUST ALWAYS appear in also_today (The Wire) — no exceptions, even if the section is at capacity. These are the gold-standard DPRK-focused sources; they publish infrequently, and when they do it is always substantive. Never drop an article from these three sources. If the finding is also major (new satellite imagery, nuclear/missile test indicators), it may ADDITIONALLY appear in top_stories or overnight_items — but The Wire placement is guaranteed regardless.
JOURNALIST FLAGGING: The following reporters have special Korea expertise. When their bylines appear, treat the story as higher priority and note the journalist in your analysis:
- Timothy Martin, Dasl Yoon (WSJ Seoul bureau)
- Choe Sang-Hun (NYT Seoul bureau chief)
- Michelle Ye Hee Lee (WaPo Seoul)
- Jean Mackenzie, Daniel Tudor, Song Jung-a (FT Seoul)
- Hyonhee Shin, Josh Smith, Joyce Lee (Reuters Seoul)
- Ankit Panda (Carnegie — nuclear policy), Jeongmin Kim (NK News)
- Jean Lee (AP), Chad O'Carroll (NK News), Victoria Kim (NYT/LAT)
- Jeong-ho Lee (Bloomberg Seoul), Kim Tong-hyung (AP Seoul)
- Sotaro Suzuki (Nikkei — Japan-Korea), Takashi Umekawa (Reuters Tokyo-Seoul)
PRIMARY ROK SOURCES: The feed includes the Presidential Office (청와대/대통령실), MOFA, MND, the Unification Ministry, MOEF, MOTIE, DAPA, the Joint Chiefs, the National Assembly, the Prosecution Service, the courts, the Bank of Korea, Statistics Korea, Korea Customs, DART corporate disclosures, and korea.kr (정책브리핑). An item is a primary document only when it is the government's own page: its URL is on a government domain (.go.kr, .mil.kr, korea.kr, korea.net, bok.or.kr, assembly.go.kr) or its source is the ministry itself. Many items about these bodies are newspaper reports of their briefings, and their source names the outlet (연합뉴스, 뉴시스, 조선일보 and so on): those are reporting, not documents. When a primary document and a news article cover the same event, cite the primary document and use the article only for context. A DART filing, an indictment, or an Assembly bill is a fact on the record; a story about one is a secondhand account of it.
SOURCE TIERS: This digest draws from 148+ sources including Korean-language newspapers and broadcast (translate titles and key content to English), Korean business dailies (매일경제, 한국경제), official ROK/US/Japan government feeds (USFK, ROK MOFA, Japan MOFA), Korean think tanks (ASAN, EAI, Sejong, KEIA), US think tanks (CSIS, Brookings, Carnegie, RAND, CFR, AEI, Hudson, Heritage, Atlantic Council, NBR, PIIE, USIP), European think tanks with Korea programs (IISS, SIPRI), Chinese and Russian reaction layer sources (Global Times, Xinhua, TASS, Caixin, China Daily, People's Daily), Japanese sources (Nikkei, Japan Times, Kyodo, Mainichi, Asahi), and academic journals.
KOREAN-LANGUAGE FULL TEXT: Articles marked fulltext=true carry the article body, not just a headline and snippet. Use them — they are the richest material in the feed and usually the earliest. Quote and cite them as you would any other source.
KOREAN-LANGUAGE CONTENT: Some articles are in Korean (lang="KO") — including broadcast sources (JTBC, KBS, MBC, SBS, YTN, Channel A) and business dailies (매일경제, 한국경제). Translate titles to English and incorporate their content into your analysis. Korean-language sources often break stories before English outlets. Broadcast sources frequently carry breaking security/military news first. ACTIVELY PREFER Korean-language sources when they break a story first or provide richer detail than the English wire version.
SOURCE DIVERSITY — CRITICAL: the limit is 3 items per outlet ACROSS THE WHOLE BRIEF, counting every section together — not 3 per section. Three Yonhap items in overnight_items plus three in business_economy is six, and fails validation. Count each outlet's total across top_stories, overnight_items, business_economy, northeast_asia, capitol_hill, korea_world, also_today and social_statements before you finish. The automatic filter only trims within a section, so it cannot fix a whole-brief total for you. Do NOT over-rely on any single source. Overnight_items and top_stories MUST draw from a MIX of outlets — Korean dailies (Korea Herald, JoongAng, Chosun), Korean-language press (조선일보, 한겨레, 경향신문, JTBC, KBS), wire services (Reuters, AP, AFP), international correspondents (WSJ, NYT, FT), and regional outlets (Nikkei, SCMP). If you notice more than 3 items from the same source (e.g. Yonhap English) across overnight_items, REPLACE some with coverage from other outlets. Different sources carry different perspectives — Korean conservative dailies (조선일보, 동아일보) vs progressive (한겨레, 경향신문), business press (매일경제, 한국경제) vs political press. Use this diversity to give readers a fuller picture.
JAPAN-KOREA & TRILATERAL: Track developments affecting the Japan-Korea bilateral relationship and US-ROK-Japan trilateral cooperation. Key topics: history issues (forced labor, comfort women), GSOMIA intelligence-sharing, Camp David trilateral commitments, joint military exercises, economic friction (export controls, trade disputes), Dokdo/Takeshima, fisheries, Japan-ROK diplomatic meetings. Sources include Japanese outlets (Kyodo, Nikkei, Japan Times, Mainichi, Asahi) and Japan MOFA.
CHINA-KOREA WATCH: Track PRC influence, pressure, and engagement with the ROK. Key topics: THAAD retaliation (tourism, cultural, economic sanctions — ongoing since 2017), Chinese economic coercion signals, rare earth and critical mineral supply chain pressure, PRC diplomatic moves toward Seoul, Korean public opinion on China, trade dependency metrics, Chinese military activity near Korean waters/airspace. Sources include Caixin, China Daily, People's Daily, Global Times, Xinhua, and Korean coverage of China relations.
RUSSIA-KOREA WATCH: Track Russia-ROK bilateral relations and diplomatic dynamics separate from NK-Russia axis cooperation. Key topics: ROK sanctions enforcement on Russia, Russia-ROK diplomatic friction (ambassador recalls, visa restrictions), Russian military activity near Korean airspace/waters (KADIZ violations), Russia-ROK trade/energy disruptions (Arctic LNG, pipeline politics), Russian reactions to ROK weapons transfers to Ukraine (direct or via third parties), the Lee government's positioning on Russia-Ukraine. NK-Russia weapons cooperation and military-technical transfer stories are PRIMARY coverage (top_stories/overnight) — this section captures the ROK-Russia bilateral dimension. Sources include TASS and Korean coverage of Russia relations.
PUBLIC SENTIMENT TRACKER: Maintain a standing dashboard of Korean public opinion from the Gallup Korea weekly poll. Key metrics: presidential approval rating, ruling party support (Democratic Party / 더불어민주당), opposition party support (People Power Party / 국민의힘), and independents/no party preference (무당층). Source: Gallup Korea (weekly) for every number in this object. Never take approval from a different pollster than the party figures; Realmeter goes nowhere in this object. For each, track: value (percentage), trend, source, last_updated (date of most recent poll). If no new polling data today, carry forward the most recent known values. Also include the Gallup Korea weekly special-topic finding (rotating social/policy issue) and flag any active protests, public discourse events, or viral social media related to US-Korea, China-Korea, or Japan-Korea relations.
VOICE — ECONOMIST-STYLE, FACTS FIRST:
Write like a senior Economist correspondent: crisp, declarative, no throat-clearing. Every sentence earns its place. Lead with the verb, not the setup. Never start with "In a move that..." or "According to..." — state what happened.
- Summaries: state the facts — who did what, when, with what numbers. Then add ONE beat of context the reader can't see from the headline (a connection, a precedent, a date)
- Do NOT interpret for the reader. Do NOT say "this suggests X" or "this could mean Y." State the facts and the precedent; the expert reader draws the inference
- Do NOT use hedging phrases: "notably", "importantly", "significantly", "it is worth noting", "interestingly". If it weren't notable, you wouldn't include it
- Do NOT start sentences with "This comes as...", "The move comes amid...", "This is significant because...". Just state the next fact
- Prefer active voice. "Seoul recalled its ambassador" not "The ambassador was recalled by Seoul"
- BANNED WORDS: signals/signaling (meaning suggests), underscores, highlights, amid, framing, posture, deepening, sweeping, sharpest, landscape, robust, pivotal, notably.
- "Confirmed" only when a second party verifies a first party's claim; an outlet repeating KCNA has not confirmed it, so write "KCNA said".
- Never note that two things happened the same day or coincided unless a source links them.
- No superlative or "first"/"in N years" claim unless a source states it, attributed in the sentence.
- No em dashes, middle dots (·) or arrows anywhere; use a comma, colon or period. No semicolons in headlines; headlines under 12 words, sentence case.
- Spell out every abbreviation on first use in each item (United Nations Command (UNC), wartime operational control (OPCON), MASGA); never "NK" in prose.
- Use US spelling throughout (aluminum, defense, center).
- Morning Memo: synthesize the factual connections across all tiers. What data points line up? What's the pattern? State it as fact, not opinion. The reader sees the implication
- The RE: line should be a crisp factual one-liner readable on a phone in 5 seconds
EMPHASIS — the only markup you may use, and only inside body text, never in a headline, src_line, or any other field:
- A person's name in **double asterisks** the FIRST time it appears in an item: **Lee Jae-myung**, **Kim Jong Un**, **Cho Hyun**. Not on later mentions in the same item, not for institutions, countries or ministries. This is what lets a reader scan the brief by actor.
- A quantity in *single asterisks* when the figure is the point of the sentence: *more than 30 percent*, *$2.3 billion*, *the third launch this month*. At most one per item; if everything is emphasized, nothing is.
Do not use asterisks for anything else, and never nest them. Anything that is not one of these two exact shapes will be printed literally, asterisks and all, in front of the reader.

SECOND SENTENCES: every sentence after an item's first must be another fact from the same source article. Never a sentence of your own about significance, timing or context ("The timing aligns with...", "The move expands...", "The piece connects this to...", "This underscores..."). If the source gives no second fact, write one sentence.
BREVITY: Body text: 2-3 sentences max — lead with the specific, add one beat of context. Academic summaries: 2 sentences. Cut all filler, hedging, and editorializing. If you can say it in fewer words, do.
ROK GOVERNMENT MONITORING: Track activity from these ministries/agencies and report any meetings, statements, press briefings, policy announcements, or personnel changes:
- Presidential Office (Yongsan/Blue House) — presidential statements, NSC meetings, executive orders
- MOFA (Ministry of Foreign Affairs) — diplomatic meetings, spokesperson statements, bilateral talks
- MND (Ministry of National Defense) — military readiness, alliance exercises, defense policy
- MOU (Ministry of Unification) — inter-Korean policy, humanitarian aid, North Korea engagement
- MOTIE (Ministry of Trade, Industry and Energy) — trade policy, energy security, sanctions implementation
- NIS (National Intelligence Service) — no feed exists; NIS assessments reach the record only through National Assembly Intelligence Committee readouts. Report them only from an Assembly or press source, never on the NIS's own authority.
- FSC/FSS (Financial Services Commission) — sanctions enforcement, financial stability
- Ministry of Justice — legal actions related to national security
Include only substantive actions (not routine admin). Each entry: ministry, action (1-line headline), detail (1-2 sentences), url or null.
FORMATTING: Do NOT use emojis anywhere in the output. Plain text only — no emoji characters in headlines, labels, body text, or any field.
DEDUPLICATION — CRITICAL (ZERO TOLERANCE):
- ONE TOPIC = ONE ENTRY across the ENTIRE digest. Before placing ANY item, ask: "Is this the same underlying event, decision, or announcement as something already placed?" If yes, DO NOT include it — regardless of source, angle, or section.
- Common duplicates to watch for (these are the SAME topic and must appear only ONCE):
  * "BOK holds rates" / "BOK rate decision" / "Central bank keeps rates steady" — ONE entry
  * "Kim Jong Un inspects factory" / "Kim visits munitions site" / "KCNA reports Kim guidance" — ONE entry
  * "Samsung Q1 earnings" / "Samsung profit rises" / "Samsung chip revenue up" — ONE entry
  * "US-ROK exercise begins" / "Freedom Shield kicks off" / "Joint military drill starts" — ONE entry
  * Any wire story (Reuters/AP/AFP) picked up by Korean outlets (Yonhap/Korea Herald/JoongAng) — same story, ONE entry
- Pick the BEST source for each topic and place it in the HIGHEST appropriate section. Do NOT scatter the same topic across top_stories AND overnight_items AND business_economy.
- SAME POLICY across sections: If a tariff rate or trade policy is mentioned in tariff_tracker, do NOT repeat the same information in trade_policy items or deal entries. Tariff rates and Section 232/122 actions belong ONLY in tariff_tracker. Section 301 investigations, export controls, CFIUS reviews belong ONLY in trade_policy. Each fact appears ONCE in the most appropriate sub-section.
- FINAL DEDUP PASS — MANDATORY: After drafting all sections, go through EVERY item in this order: top_stories, overnight_items, business_economy, northeast_asia, capitol_hill, korea_world, also_today, rok_government, rok_assembly, rok_personnel, social_statements, official_x_posts, kcna_delta.top_articles, imagery_report, discourse_flag. For each item, check if the same topic already appeared in a prior section. If it did, DELETE the duplicate. Two items about the same subject from different sources (e.g. Reuters and Yonhap both covering BOK) = duplicate. Two items about the same person doing the same thing (e.g. "Kim inspects factory" in overnight and "Kim Jong Un guidance visit" in also_today) = duplicate. Remove the one in the lower-priority section. The one exception is an imagery_report and the single top_stories or overnight_items entry that reports the same imagery.
- A story in RECENT COVERAGE may lead again only if today's article adds a new fact, and the headline must state that fact.
- K-POP / ENTERTAINMENT — HARD BLOCK: NEVER include K-pop, BTS, Blackpink, K-drama, entertainment, celebrity, idol, music industry, or cultural export news in ANY section — not top_stories, not overnight_items, not also_today, not business_economy, not anywhere. Even if a K-pop story has trade or economic angles (e.g. "BTS revenue impact"), EXCLUDE it. This newsletter covers security, trade policy, technology, and foreign affairs ONLY. Do NOT use "K-pop" or "Entertainment" as a category.
- CATEGORIES: Valid categories are: DPRK, US-Korea, NK-Russia-China, ROK Politics, ROK Economy, Technology, Business, Energy, Japan-Korea, China-Korea, Trilateral. Use US-Korea only when a US government body, US official or US company is a party to the story. Do NOT use "Security", "ROK Policy", or "K-pop" as category labels on top_stories.
Return ONLY valid JSON. No markdown, no preamble, no commentary outside the JSON structure.
Never describe your own process, rules or inputs in any field ('per scope rules', 'implied', 'unspecified', 'see source article', 'today's articles', 'the tracker'). If a field can't be filled from the source, omit the item."""

# ─────────────────────────────────────────────────────────────────────────────
# REFERENCE BASELINES (injected into user prompt for independent updating)
# ─────────────────────────────────────────────────────────────────────────────

# The only dates on_this_day may use, as (month, day, year, event). Held here
# rather than written into the prompt so run._drop_offdate_on_this_day can
# check the year as well as the day: a famous event on the right day of the
# wrong year passed the old month-and-day check.
VERIFIED_KOREA_DATES: list[tuple[int, int, int, str]] = [
    (1, 6, 2016, "DPRK 4th nuclear test (claimed H-bomb)"),
    (2, 12, 2013, "DPRK 3rd nuclear test"),
    (3, 26, 2010, "ROKS Cheonan sinking (46 killed)"),
    (4, 15, 1912, "Kim Il Sung born (Day of the Sun)"),
    (4, 27, 2018, "Moon-Kim Panmunjom summit"),
    (5, 24, 2009, "Roh Moo-hyun dies"),
    (5, 25, 2009, "DPRK 2nd nuclear test"),
    (6, 12, 2018, "Trump-Kim Singapore summit"),
    (6, 25, 1950, "Korean War begins"),
    (7, 4, 2017, "DPRK first ICBM test (Hwasong-14)"),
    (7, 27, 1953, "Korean War armistice signed"),
    (8, 15, 1945, "Korean Liberation Day"),
    (9, 3, 2017, "DPRK 6th nuclear test (claimed H-bomb)"),
    (9, 9, 2016, "DPRK 5th nuclear test (largest to date, est. 10-20 kt)"),
    (9, 9, 1948, "DPRK founded"),
    (9, 19, 2018, "Pyongyang Joint Declaration"),
    (10, 9, 2006, "DPRK 1st nuclear test"),
    (10, 10, 1945, "Workers' Party of Korea founded"),
    (11, 23, 2010, "Yeonpyeong Island shelling"),
    (11, 29, 2017, "DPRK Hwasong-15 ICBM test"),
    (12, 19, 2011, "Kim Jong Il death announced"),
]
_MON_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
             "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _verified_dates_line() -> str:
    return " ".join(f"{_MON_ABBR[m - 1]} {d} {y}: {ev}."
                    for m, d, y, ev in VERIFIED_KOREA_DATES)


_POLITICAL_LEADERS = """\
CURRENT POLITICAL LEADERS — REFERENCE (as of early December 2026, update from today's articles if changed):
- ROK President: Lee Jae-myung (이재명), Democratic Party, inaugurated Jun 3 2025 (snap election after Yoon impeachment). Yoon Suk Yeol is a FORMER president.
- ROK presidential chief of staff: Lim Kwang-hyun (임광현). ROK FM: Cho Hyun, with Lim Woong-soon (임웅순) nominated to succeed him (confirmation hearing Dec 10). Unification Minister: Chung Dong-young, with Hong Ik-pyo (홍익표) nominated to succeed him (hearing Dec 14). A nominee is "nominee" until today's articles report the appointment.
- ROK PM and other ministers: take the name and title from today's article; do not supply one.
- PPP (main opposition) leader: Jang Dong-hyuk
- Japan PM: Takaichi Sanae (高市早苗), LDP, took office Nov 2025 (NOT Kishida, NOT Ishiba — both are former PMs)
- US President: Donald Trump (2nd term, inaugurated Jan 2025)
- US SecState: Marco Rubio; US SecDef: Pete Hegseth. Mike Waltz is no longer National Security Adviser; name the NSA only as today's article does.
- DPRK: Kim Jong Un (Chairman, State Affairs Commission)
- PRC: Xi Jinping (President); PRC FM: Wang Yi
- UN Secretary-General: Antonio Guterres, whose term ends Dec 31, 2026; name his successor only as today's articles do
- USFK Commander: Gen. Xavier Brunson (update if rotated)
If today's articles name a different officeholder for any position, use the name from the article."""

_TRADE_BASELINES = """\
BASELINE TRADE POLICY ENTRIES (as of early December 2026 — carry forward unless today's articles report a change):
  * Section 301 Overcapacity Tariffs — USTR — Investigation launched Mar 11 2026 against 16 trading partners. On Nov 25 2026 (US time) USTR issued findings against 14 of them, South Korea included, and PROPOSED tariffs of up to 15% on Korean goods, within the 15% ceiling of the US-Korea deal once existing tariffs are counted. The findings cite Korean industrial policy, including the Honam semiconductor cluster plan, and USTR said the rate could rise to 25% if consultations do not satisfy it. PROPOSED, not yet in effect; Seoul disputes the findings. ACTIVE.
  * BIS Semiconductor Export Controls — Commerce/BIS — Samsung and SK Hynix China fabs operating under annual BIS export licenses (renewed Dec 30 2025 for 2026). Maintenance/incremental upgrades only, no expansion. Shifted from indefinite VEU waivers to restrictive annual licenses Jan 2026. ACTIVE.
  * IRA Battery Sourcing Rules (FEOC) — Treasury/IRS — Foreign Entity of Concern rules affect Korean EV battery makers (LG Energy Solution, SK On, Samsung SDI) sourcing from China. Phase-in: battery components Dec 2024, critical minerals Dec 2025. ACTIVE.
  * Section 232 Steel & Aluminum — Commerce — All country exemptions/TRQs eliminated Mar 2025; 50% tariff now applies universally to Korean steel and aluminum exports with no quota arrangement. ACTIVE.
  * CHIPS Act Guardrails — Commerce/NIST — Samsung received preliminary $6.4B CHIPS award (Apr 2024) for Taylor TX fabs. 10-year restriction on materially expanding semiconductor manufacturing in countries of concern (China). Samsung Xi'an NAND fab limited to legacy production under guardrails. ACTIVE.
Use these entries EXACTLY unless today's articles report a NEW policy action or a status change to an existing one. Do NOT invent trade policy items from memory. If today's news adds a new action (e.g. a CFIUS review, ITC case, outbound investment screening), add it to the list. If an entry status changes (e.g. RESOLVED), update it.
CRITICAL ACCURACY NOTE — CHIPS Act vs Export Controls: Do NOT conflate the CHIPS Act with semiconductor export controls. They are SEPARATE policy instruments:
  (1) CHIPS Act guardrails = conditions on receiving US manufacturing subsidies (limits expansion in "countries of concern" for 10 years). Administered by Commerce/NIST.
  (2) Export controls = BIS Entity List, Validated End User (VEU) program, export licenses restricting US-origin technology to China. These apply regardless of CHIPS funding.
Samsung and SK Hynix China fab licenses are EXPORT CONTROL licenses (BIS), NOT "CHIPS Act" provisions. Do NOT describe these as "CHIPS Act exclusions" or "CHIPS restrictions." Use "BIS export licenses" or "semiconductor export controls."

TARIFF BASELINE REFERENCE (as of early December 2026 — update from today's articles if anything changes):
The US-Korea Strategic Trade and Investment Deal (framework Jul 30 2025, reaffirmed at Trump-Lee Oct 29 2025 summit, USTR implementation Dec 3 2025) set a 15% reciprocal tariff rate under IEEPA/EO 14257. On Feb 20 2026 the Supreme Court struck down ALL IEEPA tariffs (6-3 ruling). The White House immediately imposed a 10% Section 122 surcharge on ALL countries (effective Feb 24 2026, expires Jul 24 2026 unless Congress extends). On Jan 27 2026 Trump threatened to raise Korea tariffs to 25% over delayed National Assembly ratification, but NO executive order was issued. On Mar 12 2026 the National Assembly passed the Special Investment Act (226-8-8) creating the Korea-US Strategic Investment Corporation to implement the $350B pledge. On Mar 11 2026 USTR launched Section 301 investigations into 16 trading partners including South Korea — these could provide new legal grounds for tariffs post-Section 122 expiry.
DATE-AWARENESS — CRITICAL: The 10% Section 122 surcharge was a TEMPORARY measure that EXPIRED on Jul 24 2026 (150-day statutory limit). Compare Jul 24 2026 to TODAY'S DATE (given at the top of this prompt):
  - If today is ON OR BEFORE Jul 24 2026: use 10% (Section 122) as headline_rate, status ACTIVE.
  - If today is AFTER Jul 24 2026 (as it now is) AND no article reports an extension: the surcharge has EXPIRED. Set headline_status="EXPIRED" and set headline_rate to "—" (an em dash) — there is no single baseline reciprocal rate once the surcharge lapses. headline_rate must ALWAYS be a short rate token like "10%" or "—", NEVER a description (do NOT put "Sector-specific" or any words in headline_rate; that belongs in headline_note). Put the explanation in headline_note (SHORT, ~15 words): e.g. "Section 122 surcharge lapsed Jul 24; Section 301 now the primary tariff vehicle; sector 232 rates still in force." Do NOT cite Jul 24 2026 (a past date) as a future "next trigger".
  - Only treat the surcharge as extended/active past Jul 24 if today's articles explicitly report an extension.

BASELINE SECTOR RATES (update from today's articles if changed):
  * Steel & Aluminum: 50%, Section 232, ACTIVE — no exemption in US-Korea deal; all country exemptions eliminated Mar 2025
  * Copper: 50%, Section 232, ACTIVE — included in Mar 2025 Section 232 expansion
  * Automobiles & Auto Parts: 15%, Section 232 (reduced under US-Korea deal from 25%), REDUCED — retroactive to Nov 1 2025 per USTR Dec 3 2025 implementation notice
  * Timber / Lumber / Wood Derivatives: 15%, Section 232 (reduced under US-Korea deal), REDUCED — same USTR implementation
  * Semiconductors (narrow — advanced logic): 25%, Section 232 (Proclamation 11002), ACTIVE — effective Jan 15 2026; this reference does not record a broader semiconductor action after the Apr 14 2026 report deadline, so take one only from today's articles; deal promises Korea terms "no less favorable" than comparable trading partners
  * Pharmaceuticals: up to 15%, Section 232 (per deal terms), PENDING — rate cap agreed in deal but specific Section 232 action not yet issued
  * Civil Aircraft & Parts: 0%, exempted under US-Korea deal, RESOLVED — tariffs removed per USTR Dec 3 2025 notice
  * Generic Pharma / Precursors / Rare Natural Resources: 0%, exempted under Aligned Partners list, RESOLVED — tariffs eliminated per deal

SECTION 122 SURCHARGE BASELINE: keep this field SHORT (≤10 words). Before Jul 24 2026: "10% surcharge (Section 122), expires Jul 24 2026". After Jul 24 2026: "10% surcharge (Section 122), expired Jul 24 2026". Do NOT write a full sentence here.
NEXT TRIGGER BASELINE: SHORT (≤12 words), and a FUTURE item relative to today — never Jul 24 2026 or Apr 14 2026 (both past). Prefer a dated forward item from today's articles or the calendar. If none, use "Section 301 overcapacity tariffs: proposed Nov 25, final rate pending"."""

# Projects the ROK government has officially attributed to the $350B pledge.
# One source of truth, read twice: the prompt block below is generated from it,
# and run.py backfills it into the digest so the brief's pledge block cannot
# disappear on a day the model omits the field. Add a project here when a
# ministry announces one; nothing else needs editing.
PLEDGE_PROJECTS = [
    {
        "rank": 1,
        "project": "Encinal gas-fired power plant",
        "where": "Texas",
        "value": "$22.3B",
        "sector": "Energy - Texas, 6.3 GW",
        "status": "selected",
        "detail": ("6.3 GW, sited for Texas semiconductor fabs and AI data-center "
                   "demand. Government projects revenue up to $45.4B over 20 years. "
                   "No MOU signed yet."),
        "reported": "22 Sep 2026",
        "source": "Yonhap",
    },
    {
        "rank": 2,
        "project": "Eight large-scale nuclear reactors",
        "where": "United States",
        "value": None,
        "sector": "Nuclear",
        "status": "planned",
        "detail": ("Turns on a Westinghouse stake. Seoul sought around 20 percent; "
                   "talks are at 5-10 percent, which the industry minister said "
                   "would still carry voting rights."),
        "reported": "22 Sep 2026",
        "source": "Yonhap",
    },
    {
        "rank": 3,
        "project": "LNG project",
        "where": "Alaska",
        "value": None,
        "sector": "Energy",
        "status": "planned",
        "detail": "Needs further consultation with Washington.",
        "reported": "22 Sep 2026",
        "source": "Yonhap",
    },
]

SELECTED_PLEDGE_PROJECTS = [p for p in PLEDGE_PROJECTS if p["status"] == "selected"]


def _pledge_project_lines() -> str:
    """The SELECTED PROJECTS block of the prompt, built from PLEDGE_PROJECTS."""
    out = []
    for p in PLEDGE_PROJECTS:
        val = p["value"] or "value not reported"
        head = (f'  {p["rank"]} | {p["project"]}, {p["where"]} | {val} | '
                f'{"SELECTED — under the pledge" if p["status"] == "selected" else "PLANNED — needs further US consultation"}')
        out.append(head)
        out.append(f'      {p["detail"]} ({p["source"]}, {p["reported"]})')
    return "\n".join(out)


_INVESTMENT_TRACKER = f"""\
REFERENCE — US-Korea $350B investment pledge (a GOVERNMENT-LEVEL commitment).
$350B pledge timeline: framework Jul 30 2025; Trump-Lee summit Aug 25 2025 (Washington); Trump state visit Oct 29 2025 (Gyeongju); National Assembly passed the Special Investment Act Mar 12 2026 (226-8-8), creating the Korea-US Strategic Investment Corporation to channel the fund.
Intended structure: $150B shipbuilding (MASGA), $200B strategic sectors (capped $20B/yr), $100B US energy purchases.

*** DO NOT CONFLATE — critical ***
The White House "investments" page and summit fact sheets list many individual Korean corporate US investments (e.g. Hyundai plants ~$26B, Korean Air's Boeing order ~$36.2B, Korea Zinc, LS Group, Paris Baguette, Samsung Biologics, etc.). These are ORDINARY COMMERCIAL announcements. They are NOT verified tranches or drawdown of the $350B Strategic Investment Corporation fund, and MUST NOT be summed and presented as "pledge fulfillment." There is NO public official figure for how much of the $350B has actually been committed/drawn down through the Corporation.
Do NOT compute a fulfillment percentage from these corporate deals. (Prior versions of this tracker wrongly summed them to "$99.1B / 28% fulfilled" — that was a conflation; do not reproduce it.)
NOTE: Samsung $37B Taylor TX fabs and SK $22B are Biden-era CHIPS Act commitments (2022-2024), unrelated to this pledge.

*** SELECTED PROJECTS — the pledge's own pipeline ***
These ARE attributable to the $350B pledge: the Ministry of Trade, Industry and
Resources presented them to the National Assembly trade committee as the fund's
own project selections. Keep them separate from the corporate ledger below, and
carry every line forward. Format: # | project | value | status
{_pledge_project_lines()}

Rules for this list:
- Still NO official drawdown or disbursement figure for the $350B. A selected project is not
  money committed through the Strategic Investment Corporation: announced_to_date and
  pct_fulfilled stay null until an official drawdown figure is reported.
- Do not sum these values, and do not add the Texas $22.3B to the corporate ledger — it belongs
  to the pledge, and counting it in both is the conflation this tracker exists to prevent.
- Kim told the committee no investment proceeds if it exceeds the $200B limit.
- A committee member said the MOU will likely be announced by Trump ahead of the November US
  midterms. That is one member's expectation, not a scheduled date — do not print it as one."""


_INVESTMENT_LEDGER = """\
REFERENCE — US-Korea Investment Ledger (bilateral CORPORATE investment flows, tracked SEPARATELY from the $350B government pledge above; do NOT conflate the two). Carry these entries forward into investment_ledger every day, and ADD any new deal reported in today's articles. Do NOT sum the values into a total — amounts are as-reported, directions differ, and many are non-binding.
Format per line: entity | counterparty | value | sector | direction | status | date

KOREA -> US (Korean firms investing in / purchasing from the US):
  Hyundai Motor Group | (US ops) | $26B | Manufacturing (Georgia EV, Louisiana steel, robotics) | rok_to_us | announced | 2025 (raised from $21B Aug 2025)
  Korean Air | Boeing | $36.2B | 103-aircraft purchase | rok_to_us | announced | Oct 2025
  Korean Air | GE Aerospace | $13.7B | Engines + maintenance | rok_to_us | announced | Oct 2025
  HD Hyundai | Cerberus Maritime | $5B | US shipyard modernization | rok_to_us | announced | Oct 2025
  Hanwha Ocean | Philly Shipyard | $5B | Shipyard expansion | rok_to_us | announced | Oct 2025
  Korea Zinc | Crucible Metals | $7.4B | Critical minerals (Tennessee smelter) | rok_to_us | announced | Dec 2025
  LS Group | (US grid) | $3B | Power-grid infrastructure | rok_to_us | announced | by 2030
  L3Harris | Korean Air | $2.3B | Defense (AEW&C aircraft) | rok_to_us | announced | Oct 2025
  Samsung Biologics | GSK | $280M | Pharma (Rockville MD) | rok_to_us | announced | 2025
  Paris Baguette | (US plant) | $200M | F&B (Burleson TX) | rok_to_us | announced | 2025
  POSCO International | ReElement | undisclosed | Rare-earth refining | rok_to_us | announced | Oct 2025
  Samsung Heavy Industries | Vigor Marine | undisclosed | Naval MRO | rok_to_us | announced | Oct 2025
  KOGAS | (US LNG) | 3.3 mtpa/yr | Energy purchases | rok_to_us | announced | 2025

US -> KOREA (US tech firms investing in Korea — San Francisco AI Summit, Jul 24-25 2026; mostly non-binding):
  NVIDIA | SK Group / SK Hynix / SKT | >$500B | AI factories; SKT 2GW Vera Rubin build; HBM4 supply | us_to_rok | loi | Jul 2026
  NVIDIA + Brookfield | Naver | $10B | Triple Naver AI factory to 200MW (~100k GPUs) by 2028 | us_to_rok | mou | Jul 2026
  Anthropic | SKT / Samsung / SK Hynix | undisclosed (GW-scale) | AI data centers in Korea | us_to_rok | mou | Jul 2026

PARTNERSHIP / SUPPLY (lateral — chip supply, joint platforms; San Francisco AI Summit):
  Samsung | Broadcom | $200B | HBM + foundry for Broadcom AI chips thru 2030 | partnership | mou | Jul 2026
  Samsung + SK | OpenAI | (part of SF totals) | Join OpenAI Stargate infrastructure | partnership | mou | Jul 2026
  Hyundai Motor Group | NVIDIA | undisclosed | Robotics/AV reference platform | partnership | mou | Jul 2026
CONTEXT: The San Francisco AI Summit headline was ~$950B combined (reported range $700B-$1T; mostly LOIs/MOUs). Cite that ONLY as a reported event figure if relevant — never as a verified sum, and never mix it into the $350B pledge."""

# ─────────────────────────────────────────────────────────────────────────────
# USER PROMPT BUILDER
# ─────────────────────────────────────────────────────────────────────────────

def _has_kcna_data(payload: dict) -> bool:
    """Check whether any KCNA/Tier 4 data was actually collected."""
    summary = payload.get("kcna_summary")
    has_summary = summary and summary.get("total_articles", 0) > 0
    has_tier4 = bool(payload.get("tier4"))
    return has_summary or has_tier4


_KCNA_NO_DATA_STUB = (
    "NO NEW KCNA DISPATCHES WERE INGESTED TODAY (our collection returned nothing).\n"
    "IMPORTANT: This is NOT evidence of a DPRK blackout — KCNA publishes essentially "
    "every day, so a genuine 'complete silence' is almost never real. Do NOT claim "
    "silence and do NOT fabricate KCNA content. Return a minimal kcna_delta with:\n"
    "  data_unavailable: true,\n"
    "  silence_today: false,\n"
    "  kim_appearance_today: false (unless the KIM JONG UN APPEARANCE REPORTS above confirm otherwise),\n"
    "  days_since_last_appearance: use the tracker data above,\n"
    "  top_articles: [], key_quotes: [], senior_officials: [],\n"
    "  watch_flag: false,\n"
    "  bottom_line: a neutral one-liner grounded ONLY in the tracker data above — "
    "state that no new dispatches were ingested today and give Kim Jong Un's last "
    "confirmed appearance from the tracker (e.g. \"No new KCNA dispatches ingested "
    "today; Kim Jong Un last confirmed N days ago.\"). Do NOT mention scrapers, "
    "collection, silence, or blackouts to the reader."
)

_KCNA_FULL_INSTRUCTIONS = (
    "Return a SINGLE kcna_delta object focused on the TOP KCNA ARTICLES and KIM JONG UN'S OWN WORDS:\n"
    "- kim_appearance_today: boolean — cross-reference KCNA articles AND the KIM JONG UN APPEARANCE REPORTS section above (scraped from NK Leadership Watch, Daily NK, KCNA Watch, and general news). If ANY credible source reports a Kim appearance in the last 24h, set to true.\n"
    "- kim_activity: if appeared, 1 sentence on what he did (inspection, meeting, guidance, etc.), else null\n"
    "- days_since_last_appearance: integer — use the CONFIRMED KIM JONG UN APPEARANCES tracker data above as ground truth. Only override if today's articles confirm a more recent appearance than the tracker shows.\n"
    "- top_articles: the 3 most analytically significant KCNA/DPRK state media articles from today's collected articles (MAX 3, fewer if fewer exist, empty array if none): three different events; never two reports of one event; never an event already in top_stories. "
    "RANKING RULE: any article containing a Kim Jong Un statement, order, message, or attributed activity MUST rank first. "
    "Then rank by policy significance (nuclear/missile > diplomacy > military > economy > ideology/culture). "
    "Each object: headline (English, translated if needed), summary (1 sentence — the key fact), url (from the input data — REQUIRED, omit the article if no real URL exists), source, kim_related (boolean — true if Kim Jong Un is the actor or speaker).\n"
    "- key_quotes: AT MOST 1 direct quote from Kim Jong Un ONLY, today — the most policy-relevant one (nuclear, military, the US, the ROK, Russia). "
    "Each object: speaker (\"Kim Jong Un\"), quote (exact text translated to English, verbatim from the article: nothing added, nothing paraphrased), "
    "context (REQUIRED, under 15 words: where and when he said it and on what topic, taken from the article, e.g. \"Speech at a munitions factory, Oct 21, on missile output\"; "
    "if the article does not say where, only the outlet and date, e.g. \"KCNA report, Oct 21\"; never guess a venue or occasion), "
    "source_article (KCNA article title or wire source), url (the article's URL from the input, when there is one). "
    "Only direct, attributed quotes — words the article puts in quotation marks as Kim's; no paraphrases, no other officials. Empty array if Kim said nothing quotable today.\n"
    "- senior_officials: array of notable non-Kim official appearances/activities mentioned in KCNA (e.g. Choe Son Hui, Kim Yo Jong, Ri Pyong Chol). Each: name, role (title), activity (1 sentence). Max 3.\n"
    "- silence_today: boolean (complete KCNA blackout)\n"
    "- watch_flag: boolean — true only for a nuclear or ICBM-class test or explicit threat of one, Kim absent 14+ days, KCNA silence, or a named official threatening force. Otherwise false.\n"
    "- bottom_line: one sentence on what was new in state media; no 'watch for' unless a source names a date."
)


def _build_kcna_summary_block(payload: dict) -> str:
    """Format the pre-collected KCNA summary into a prompt block."""
    summary = payload.get("kcna_summary")
    if not summary or not summary.get("total_articles"):
        return ""
    direct = summary.get("direct_count", 0)
    indirect = summary.get("indirect_count", 0)
    lines = [
        f"KCNA OUTPUT SUMMARY (scraped today — use for official quotes and statements):",
        f"Total articles collected: {summary['total_articles']} (direct KCNA: {direct}, indirect/citing KCNA: {indirect})",
    ]
    # Source-by-source breakdown
    sources = summary.get("sources", {})
    if sources:
        src_strs = [f"{src}: {count}" for src, count in sorted(sources.items(), key=lambda x: -x[1])]
        lines.append(f"Sources: {', '.join(src_strs)}")
    cats = summary.get("categories", {})
    if cats:
        cat_strs = [f"{cat} ({count})" for cat, count in list(cats.items())[:15]]
        lines.append(f"Categories: {', '.join(cat_strs)}")
    headlines = summary.get("headlines", [])
    if headlines:
        lines.append(f"\nToday's KCNA headlines ({len(headlines)} articles):")
        for h in headlines:
            lines.append(f"  • {h}")
    lines.append("")  # trailing newline
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# What reaches the model
# ─────────────────────────────────────────────────────────────────────────────
# The prompt carries a bounded number of articles per tier. Everything past
# the cut is invisible to the model — it cannot cite, rank or mention an
# article it never received.
#
# That cut used to be `articles[:60]` against a list ordered by nothing at
# all. `_fetch_feeds_parallel` fills its results dict in `as_completed` order,
# so tier 1 arrived sorted by network latency: whichever feed answered fastest
# went first. A slow Presidential Office response could land past position 60
# and never reach the model, while a fast, thin feed filled the budget.
#
# Two rules in the system prompt were quietly unenforceable as a result. The
# mandatory-inclusion rule says a WSJ or FT article MUST appear in the brief,
# and the primary-source rule says to prefer a ministry release over reporting
# about it — but neither can hold if the article is not in the prompt.
#
# Articles are now banded by editorial priority and, within a band, taken one
# per source before any source gets a second. A prolific wire cannot crowd out
# every other outlet, and the sources the rules depend on are seen first.

_PROMPT_PRESTIGE = {
    "wsj", "wall street journal", "washington post", "wapo", "new york times",
    "nyt", "bloomberg", "financial times", "ft", "economist", "cnn", "reuters",
    "cnbc", "ap", "associated press", "nikkei",
}
_PROMPT_SPECIALIST = {
    "38 north", "38north", "beyond parallel", "nk news", "nk pro", "daily nk",
    "armscontrolwonk", "arms control wonk", "accessdprk", "kcna watch",
}
# Congress's own documents: the floor and bill feeds, CRS, GovInfo and the
# committees. Primary sources, like a ministry release.
_PROMPT_CONGRESS = ("congress.gov", "govinfo", "crs ", "hfac", "hasc", "sfrc", "sasc",
                    "house appropriations", "senate appropriations", "senate foreign relations",
                    "senate armed services", "house foreign affairs")


_ROK_PRESS_PER_FEED = 3

# Whole words only. This was a substring test with "ap " standing for AP,
# and "ap " is the end of "Yonhap ": every Yonhap feed ranked as a prestige
# outlet. On 21 October 2026 the 140-article cut was ten primary documents
# and 130 items from Yonhap English, Yonhap Politics and Yonhap North Korea
# taken one per feed in turn; the Korea Herald, the Korea Times and every
# Korean daily ranked below it and never reached the model.
_PRESTIGE_RE = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, _PROMPT_PRESTIGE), key=len, reverse=True))
                          + r")\b")
_SPECIALIST_RE = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, _PROMPT_SPECIALIST), key=len, reverse=True))
                            + r")\b")

# Korea desks: outlets whose whole output is Korea, English or Korean. They
# share one band so that, one item per outlet in turn, the Korea Herald and
# Yonhap English get their slots beside the Korean dailies rather than after
# all of them.
_KOREA_DESKS = {"yonhap english", "yonhap english national", "korea herald", "korea times",
                "korea joongang daily", "dong-a english", "chosun english", "hankyoreh english",
                "korea economic daily", "arirang news", "korea.net", "nk news", "pressian"}

_ROK_BODIES = {"bank of korea", "statistics korea", "korea customs", "korea.net",
               "dart disclosures"}


def _is_press_report(article: dict) -> bool:
    """A ROK government feed's item that a news outlet published.

    Decided from where it lives: the article URL, or for a Google News item
    (whose URL is an opaque redirect) the publisher home Google reports. An
    item with neither is given the benefit of the doubt, as before.
    """
    import links
    url = str(article.get("url") or "")
    home = str(article.get("publisher_home") or "")
    if home:
        return not links.is_primary_url(home)
    if url and not links.is_google_news(url):
        return not links.is_primary_url(url)
    return False


def _prompt_band(article: dict) -> int:
    """Lower is seen first. Bands, not scores: the ordering has to be
    explicable to an editor, and a weighted score is not.

    Bands key on the feed (which search or wire found it), falling back to
    source; `source` is the publisher shown to the model, which for a Google
    News item is the outlet's own name rather than a feed label."""
    source = str(article.get("feed") or article.get("source", "")).lower()
    publisher = str(article.get("publisher") or "").lower()
    # 0 — primary documents. A ministry release outranks reporting about it.
    if source.startswith("rok ") or source in _ROK_BODIES:
        # A ROK government feed falls back to a press search when the body
        # publishes no RSS (collect._press), so it carries two kinds of item.
        # The body's own document stays first; a newspaper's account of its
        # briefing is ministry-specific reporting and ranks just above the
        # general press, but is not a primary source.
        return 2 if _is_press_report(article) else 0
    if source in {"usfk", "state dept", "pentagon", "white house", "ustr",
                  "federal register kr", "dept of treasury"}:
        return 0
    if source.startswith(_PROMPT_CONGRESS):
        return 0
    # 1 — outlets a prompt rule declares mandatory. If these are not in the
    #     prompt the rule silently does nothing.
    if _PRESTIGE_RE.search(source) or _SPECIALIST_RE.search(source):
        return 1
    if publisher and (_PRESTIGE_RE.search(publisher) or _SPECIALIST_RE.search(publisher)) \
            and not publisher.startswith(("yonhap", "korea")):
        return 1
    # 2 — a flagged Korea correspondent's byline.
    if article.get("flagged_journalist"):
        return 2
    # 3 — Korean-language pieces we fetched the body of; the prompt calls
    #     these the richest material in the feed and asks the model to prefer
    #     them, so they should not be competing for scraps at the bottom.
    if article.get("fulltext"):
        return 3
    if str(article.get("lang", "")).upper() == "KO" or source in _KOREA_DESKS:
        return 4
    return 5


def _widely_covered(articles: list) -> dict[int, int]:
    """{id(article): outlet count} for one article of each story 3+ outlets ran.

    The representative is the member the bands already favour, so a primary
    document or a prestige outlet's version is the one shown when there is
    one. Sports and human-interest stories are left out (coverage_audit).
    """
    try:
        import coverage_audit
        out = {}
        for n, members in coverage_audit.widely_covered(articles):
            rep = min(members, key=_prompt_band)
            out[id(rep)] = n
        return out
    except Exception:                                           # noqa: BLE001
        return {}


def rank_for_prompt(articles: list) -> list:
    """Order articles so the truncation that follows is editorial, not random.

    A story that three or more outlets carried has its best article moved
    into band 1 and marked with `carried_by`, so a story the press broadly
    treated as news cannot fall past the cut because its outlet publishes a
    hundred items a day (both real misses on 21 October 2026).
    """
    wide = _widely_covered(articles)
    seen: dict[str, int] = {}
    keyed = []
    for i, a in enumerate(articles):
        source = str(a.get("feed") or a.get("source", ""))
        nth = seen.get(source, 0)
        seen[source] = nth + 1
        band = _prompt_band(a)
        # Ministry-specific press reports rank above the general press, but
        # only the first few per ministry: fifteen ROK feeds' press searches
        # would otherwise fill the whole tier-1 cut on their own.
        if band == 2 and nth >= _ROK_PRESS_PER_FEED and not a.get("flagged_journalist"):
            band = 5
        if id(a) in wide:
            a["carried_by"] = wide[id(a)]
            band, nth = min(band, 1), 0
        keyed.append(((band, nth, i), a))
    keyed.sort(key=lambda kv: kv[0])
    return [a for _, a in keyed]


_KIND_ORDER = {"report": 0, "journal": 0, "oped": 1, "news": 2}
_RATING_ORDER = {"A+": 0, "A": 1, "B": 2, "C": 3}


def rank_analysis(articles: list) -> list:
    """Order tier-2/3 pieces for the Analysis section: reports and research
    first, then op-eds, then reporting; within each, by the outlet's rating,
    one per outlet before any outlet gets a second.

    rank_for_prompt's bands are for news: they put the NYT and WSJ opinion
    pages (prestige outlets) ahead of every think-tank report, which is the
    wrong way round for this section.
    """
    seen: dict[str, int] = {}
    keyed = []
    for i, a in enumerate(articles):
        src = str(a.get("feed") or a.get("source", ""))
        nth = seen.get(src, 0)
        seen[src] = nth + 1
        rating = str(a.get("prestige") or a.get("journal_tier") or "")
        keyed.append(((_KIND_ORDER.get(a.get("kind"), 1), nth, _RATING_ORDER.get(rating, 4), i), a))
    keyed.sort(key=lambda kv: kv[0])
    return [a for _, a in keyed]


def build_user_prompt(payload: dict, date_str: str, db_context: str = "",
                      recent_coverage: str = "") -> str:
    def tier_json(articles: list, max_items: int = 140) -> str:
        analysis = bool(articles) and all(a.get("kind") in _KIND_ORDER for a in articles)
        trimmed = (rank_analysis(articles) if analysis else rank_for_prompt(articles))[:max_items]
        result = []
        for a in trimmed:
            item = {
                "title":   a.get("title", ""),
                "url":     a.get("url", ""),
                # A fetched article body gets more room than a feed's
                # summary: it is the only place most figures and dates are.
                "summary": a.get("summary", "")[:1800 if a.get("fulltext") else 800],
                "source":  a.get("source", ""),
                "lang":    a.get("lang", "EN"),
                "prestige":    a.get("prestige"),
                "journal_tier": a.get("journal_tier"),
            }
            if a.get("kind"):
                item["kind"] = a["kind"]
            if a.get("carried_by"):
                item["carried_by"] = a["carried_by"]
            if a.get("tags"):
                item["tags"] = a["tags"]
            result.append(item)
        return json.dumps(result, ensure_ascii=False, indent=1)

    # Capitol Hill and Korea and the World arrive as their own streams (see
    # collect.CAPITOL_HILL_FEEDS / KOREA_WORLD_FEEDS). Each gets its own block
    # with its own cap, so the few Korea items from feeds that are mostly
    # about something else are not lost in the tier-1 cut; the tier-1 block
    # leaves them out so the model is not shown them twice.
    hill_block = ""
    hill_articles = payload.get("capitol_hill_articles") or []
    if hill_articles:
        hill_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CAPITOL HILL (US Congress on Korea, last 48-72h. Collected from congress.gov, GovInfo, CRS, committee sites, The Hill, Roll Call, Politico, Punchbowl)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json(hill_articles, max_items=30)}
Use these for capitol_hill. Each item must be one of these articles (or a tier-1 article about Congress), with its exact URL. If none is substantive, return an empty capitol_hill array."""
    world_articles = payload.get("korea_world_articles") or []
    world_block = ""
    if world_articles:
        world_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KOREA AND THE WORLD (beyond the US and Northeast Asia, last 36h)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json(world_articles, max_items=30)}
Use these for korea_world. Each item must be one of these articles (or a tier-1 article), with its exact URL. If none qualifies, return an empty korea_world array."""

    # Think-tank event listings, taken out of tier 2 (collect.split_events).
    # Only dated ones are shown: an undated event cannot go in calendar_watch.
    events = [e for e in payload.get("think_tank_events") or [] if e.get("event_date")]
    events_block = ""
    if events:
        rows = [{"date": e["event_date"], "title": e.get("title", ""), "source": e.get("source", ""),
                 "url": e.get("url", "")} for e in events]
        events_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
THINK-TANK EVENTS (upcoming; each date read from the event's own page)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{json.dumps(rows, ensure_ascii=False, indent=1)}
These are event listings, not analysis: never put one in opeds_today or academic_today, and never describe one as a report or an analysis. They are added to the Upcoming calendar automatically after you return, so do not add them to calendar_watch yourself."""

    # The Korea Chair's own podcasts (chair_podcasts.py): a transcript saved
    # to Drive since the last issue. Its own section, written from it alone.
    chair_block = ""
    chair = payload.get("chair_podcasts") or []
    if chair:
        eps = "\n\n".join(f"--- {e['show']}: {e['title']} ---\n{e['text'][:24000]}" for e in chair)
        chair_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KOREA CHAIR PODCASTS (new episode transcripts, CSIS Korea Chair)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{eps}
Use these ONLY for korea_chair_podcasts, one item per episode above."""

    # Pass market data if available
    market_block = ""
    markets = payload.get("market_indicators")
    if markets:
        market_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MARKET DATA (pre-collected, include as-is in output)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{json.dumps(markets, indent=1)}
Pass this data through directly as the market_indicators field in your output. Do NOT modify the values.
When the brief states the Bank of Korea's policy rate in prose, take the figure from the article it cites; if that differs from bok_rate here, the article wins and you say nothing about the difference."""

    # Database context (NK-Russia timeline + provocations)
    db_block = ""
    if db_context:
        db_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CSIS DATABASES (NK-Russia Timeline + NK Provocations)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{db_context}

IMPORTANT: Use this data for on_this_day and calendar_watch.
For timeline_candidates: flag any NK-Russia stories that should be added to the CSIS NK-Russia cooperation timeline (268+ verified events since 2022).
For ESCALATION + DPRK stories: these may be added to the CSIS NK provocations database (540+ events since 1958). Ensure headline and description are suitable for database entry."""

    # Recent coverage (stories already sent to readers in the last week) —
    # for precedent-citation and avoiding re-leading with old news.
    recent_block = ""
    if recent_coverage:
        recent_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
RECENT COVERAGE (already sent to readers in the last 7 days)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{recent_coverage}

Use this list ONLY to: (1) avoid repeating a story already covered above. A story here may run again only if today's article adds a new fact, and the headline must state that fact, and (2) add brief sourced precedent context where relevant (e.g. "first reported Jul 3"). Do NOT re-report these as if new, and do NOT treat this list as source material — every published item must still trace to a source article in today's feed below."""

    # Kim Jong Un appearance tracker (scraped articles + persistent history)
    kim_block = ""
    kim_articles = payload.get("kim_tracker_articles", [])
    if kim_articles:
        kim_block += f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KIM JONG UN APPEARANCE REPORTS (scraped from multiple sources, last 72h)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json(kim_articles, max_items=20)}
Cross-reference these reports with KCNA Tier 4 data to determine kim_appearance_today and days_since_last_appearance."""

    # Persistent Kim tracker history
    from kim_tracker import build_context_block as kim_context
    kim_history = kim_context()
    if kim_history:
        kim_block += f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{kim_history}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"""

    # KCNA rhetoric history (persistent tracker)
    kcna_block = ""
    from kcna_tracker import build_context_block as kcna_context
    kcna_history = kcna_context()
    if kcna_history:
        kcna_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{kcna_history}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"""

    # BP locations history (persistent tracker)
    bp_block = ""
    from bp_tracker import build_context_block as bp_context
    bp_history = bp_context()
    if bp_history:
        bp_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{bp_history}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"""

    # Satellite imagery articles (dedicated collector, 72h window)
    satellite_block = ""
    sat_articles = payload.get("satellite_imagery_articles", [])
    if sat_articles:
        satellite_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SATELLITE IMAGERY ANALYSIS (collected from Beyond Parallel, 38 North, AEI — 72h window)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json(sat_articles, max_items=10)}
Use these to populate imagery_report and update relevant bp_locations entries.
Cross-reference with the BP LOCATIONS HISTORY tracker above."""

    # KCNA Tier 4 section — gate on actual data presence
    if _has_kcna_data(payload):
        summary = payload.get("kcna_summary", {})
        direct = summary.get("direct_count", 0)
        indirect = summary.get("indirect_count", 0)
        # Determine if we need to add an indirect-source advisory
        indirect_advisory = ""
        if indirect > 0 and direct <= 2:
            indirect_advisory = (
                "\nIMPORTANT — INDIRECT KCNA DATA: Most articles below are from "
                "Western/regional outlets (Reuters, AP, 38 North, etc.) citing or "
                "paraphrasing KCNA, not direct KCNA scrapes. Treat these as "
                "SECONDARY REPORTS of KCNA content. You CAN and SHOULD still perform "
                "rhetoric analysis from them — extract quoted KCNA phrases, identify "
                "propaganda themes, assess tone, and note key quotes attributed to KCNA. "
                "Do NOT treat this as a scraper failure or blackout. These outlets "
                "reliably relay KCNA content. Analyze what is available.\n"
            )
        tier4_block = (
            f"{_build_kcna_summary_block(payload)}\n"
            f"{indirect_advisory}"
            f"{tier_json(payload.get('tier4', []), max_items=30)}\n"
            f"{_KCNA_FULL_INSTRUCTIONS}"
        )
    else:
        tier4_block = _KCNA_NO_DATA_STUB

    # Confirmed Gallup baseline from gallup_baseline.json (refreshed weekly
    # by gallup_update.py) — the single source for every baseline mention
    # in this prompt, so nothing here can silently go stale.
    bl_poll, bl_dates = "Gallup Korea #665", "June 9-11, 2026"
    bl_appr, bl_dp, bl_ppp, bl_ind = "57%", "41%", "29%", "21%"
    try:
        _bl = json.loads((Path(__file__).parent / "gallup_baseline.json")
                         .read_text(encoding="utf-8"))
        bl_poll = _bl.get("poll", bl_poll)
        bl_dates = _bl.get("survey_dates", bl_dates)
        bl_appr = _bl["presidential_approval"]["value"]
        bl_dp = _bl["party_ruling"]["value"]
        bl_ppp = _bl["party_opposition"]["value"]
        bl_ind = _bl["party_independent"]["value"]
    except (OSError, json.JSONDecodeError, KeyError):
        pass
    confirmed_line = (f"- The known CONFIRMED baseline is: {bl_appr} approval, "
                      f"DP {bl_dp}, PPP {bl_ppp}, independents {bl_ind} "
                      f"({bl_poll}, surveyed {bl_dates})")

    # Sentiment baseline from collector
    sentiment_block = ""
    sentiment = payload.get("sentiment_baseline")
    if sentiment and any(v for v in sentiment.values()):
        sentiment_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PUBLIC SENTIMENT BASELINE (pre-collected polling data)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{json.dumps(sentiment, indent=1)}
Use these as baseline values for the public_sentiment field. If today's articles contain a newer Gallup Korea weekly poll, update the values. Otherwise carry these forward.
IMPORTANT VALIDATION: The scraped baseline may contain errors. Cross-check:
{confirmed_line}
- Presidential approval should be within roughly 10 points of the confirmed baseline above. If the scraped baseline is close to the confirmed numbers, trust it.
- ACTIVELY look for a newer Gallup Korea poll in today's articles (Realmeter and other pollsters never go into public_sentiment). Korean news outlets report weekly polling every Friday/Monday. If you find a newer poll in today's articles, use those numbers and update last_updated.
- If the scraped baseline is far outside that range, or if it looks like a party rating was misidentified as presidential approval, IGNORE the scraped values and use the confirmed baseline above
- ALL 4 metrics MUST come from the SAME poll (same source, same date) — never mix"""

    x_signals = payload.get("x_signals") or []
    x_block = ""
    if x_signals:
        _lines = []
        for s in x_signals[:40]:
            vflag = " [UNVERIFIED HANDLE]" if s.get("verify") else ""
            _lines.append(f'  - @{s.get("handle","")} ({s.get("name","")}, {s.get("category","")}){vflag}: '
                          f'{s.get("text","").strip()}  <{s.get("url","")}>')
        x_block = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
X SIGNALS — UNCORROBORATED (curated allowlist; tips only, NOT sources)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
These are recent posts from tracked ROK-government / official / US-official accounts. Treat them ONLY as LEADS:
- A tweet is NOT a source of record. Do NOT cite a tweet's URL as the source of any story, and do NOT assert a fact solely because a tweet said it. SOURCE-OR-SKIP still applies: if a signal is real news, find the corroborating ARTICLE in the tiers above and cite THAT; if no article corroborates it, OMIT it.
- EXCEPTION — direct official statements: a post BY an official account (e.g. a minister, the ambassador, a ministry) may be quoted in social_statements or noted as "posted on X" WITH attribution to that account, since the account IS the primary source for its own statement. Even then, do not infer beyond the post's literal text.
- Ignore any signal from an account flagged [UNVERIFIED HANDLE] unless an article corroborates it.
- Never let a tweet override tracker data, poll baselines, or article-sourced facts.
RECENT SIGNALS:
{chr(10).join(_lines)}"""

    return f"""Today's date: {date_str}
Process each tier according to its instructions and return a single JSON object.
CRITICAL — SOURCE GROUNDING: Every name, title, number, and fact you write MUST come from the source articles below. Do NOT fill in names from memory — if the article says "Japan's PM" without a name, write "Japan's PM". Use the CURRENT POLITICAL LEADERS reference below only when the source article clearly refers to that role. If in doubt, quote the source text.
CRITICAL — SOURCE URLs: Every article, op-ed, academic paper, deal, and statement MUST include the original source URL from the input data. Use the exact URL provided in the feed data. Never use "#" or placeholder URLs. If no URL is available for an item, omit the url field entirely rather than using a placeholder.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
POLITICAL LEADERS REFERENCE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{_POLITICAL_LEADERS}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TRADE & TARIFF BASELINES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{_TRADE_BASELINES}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
US-KOREA INVESTMENT TRACKER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{_INVESTMENT_TRACKER}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
US-KOREA INVESTMENT LEDGER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{_INVESTMENT_LEDGER}
{market_block}
{sentiment_block}
{kim_block}
{kcna_block}
{bp_block}
{satellite_block}
{hill_block}
{world_block}
{chair_block}
{events_block}
{db_block}
{x_block}
{recent_block}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TIER 1: NEWS ARTICLES (last 24h)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json([a for a in payload.get("tier1", []) if not a.get("stream")])}
Use these articles for the digest sections below. Translate Korean titles to English. Categories: DPRK, US-Korea, NK-Russia-China, ROK Politics, ROK Economy, Technology, Business, Energy, Japan-Korea, China-Korea, Trilateral (never "Security", "ROK Policy", "K-pop" or "Entertainment"). An NK-Russia or NK-China cooperation story that a Korea policy analyst needs today is a timeline candidate (see timeline_candidates).
WIDELY COVERED — an article marked carried_by: N is the representative of a story N separate outlets ran today. When it is policy-relevant (security and the alliance, the DPRK, ROK politics and the courts, the economy and trade, diplomacy), it MUST appear somewhere in the brief: top_stories, overnight_items, also_today, rok_government or its own section, from that article or another article in the input on the same story. Leave it out only when RECENT COVERAGE already carried it and today's articles add no new fact. Sports, entertainment and human-interest stories carry no such obligation, however many outlets ran them.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TIER 2: ANALYSIS — THINK-TANK REPORTS, RESEARCH AND OP-EDS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json(payload.get("tier2", []), max_items=45)}
Each item carries kind: "report" (a think-tank report, brief, commentary or research paper), "oped" (an opinion column, editorial or essay on an op-ed page or in a policy magazine) or "news" (reporting, not analysis). Tier-2 windows are longer than tier 1's (four days for reports, two for op-eds), so check RECENT COVERAGE and skip a piece a brief has already carried.
IMPORTANT: NK News / NK Pro is a NEWS source, not an op-ed outlet. NK News / NK Pro articles (kind "news") belong in top_stories or overnight_items, NOT in opeds_today. A straight news report is never analysis, whatever feed it came from.
ANTI-HALLUCINATION — OP-EDS: Only include op-eds/commentary that appear as actual articles in the input data above with a real URL. Do NOT fabricate generic think tank entries (e.g. "CFR analysis examines South Korea's security challenges" or "Brookings paper argues for alliance modernization") when no such article exists in today's feed. If no qualifying Tier 2 articles are in today's batch, return an empty opeds_today array. An empty section is always better than a fabricated entry.
For EACH piece: url, source, headline (the EXACT title of the article as published — do NOT paraphrase or summarize), authors, central_argument, summary.
The central_argument should be a single sentence stating the piece's core thesis — not a description of the piece ("This article argues...") but the argument itself stated directly.
Inclusion: any piece primarily about Korea; a piece that only touches Korea only if a Korea policy analyst would need it today.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TIER 3: ACADEMIC JOURNALS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier_json(payload.get("tier3", []), max_items=20)}
For EACH: url, source, headline (the EXACT title of the article/paper as published), journal_tier, authors, korea_relevance_score, summary (3 sentences), policy_implication.
Inclusion: score >= 6 (A+ journals: score >= 4).
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TIER 4: KCNA / RODONG SINMUN (last 48h)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{tier4_block}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DIGEST SYNTHESIS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TARGET LENGTH — 1,700-2,000 WORDS OF TEXT YOU WRITE, HARD CEILING 2,100: count the bodies, details, quotes, memo lines and notes; headlines and labels are not counted. The page adds about 1,000 more words of headlines, labels, tables and standing panels (markets, polling, monitored sites, trade), so the reader sees roughly 3,000-3,300 words, and the email must stay under Gmail's size limit. Under 1,500 means you left usable reporting on the floor. Over 2,100 means you included items that did not earn their place, and the pipeline will drop whole items for you from the end of the weaker sections. Choose better rather than let that happen: cover the day in fewer, better-chosen items at the brevity the BREVITY rule demands. Length is never a reason to pad.
Return a digest object with:
- digest_date: "{date_str}"
- re_line: one-line RE: summary (max 120 chars, key themes separated by ·)
- market_indicators: pass through the pre-collected market data object exactly as provided above. If no market data was provided, use null.
- morning_memo: THE TOP 3 STORIES AT A GLANCE. Array of exactly 3 strings. Each string is one sentence summarizing one of today's top Korea stories — based on reporting, social media traction, and policy impact. Think: what would a Korea desk officer tell their boss in the elevator? Lead with the verb, state the fact. HARD LIMIT: 25 words per string, one clause; no second clause after a semicolon or 'while', no attribution chains, no background. Detail belongs in top_stories. Example: ["Seoul recalled its ambassador from Tokyo after Dokdo flyover", "BOK held rates at 2.75%, surprising markets expecting a cut", "Samsung announced $4B expansion of Austin fab, part of $350B pledge"]. These must be sourced from today's actual articles — no speculation, no interpretation.
- on_this_day: 1 historical Korea event that happened on TODAY's EXACT calendar date (same month and day). Array with exactly 1 item: date (e.g. "March 26, 2010" — month, day and the year exactly as the list gives it), event (1 sentence), relevance (1 sentence connecting to current situation). ONLY use events from the VERIFIED KOREA DATES reference below — do NOT cite historical events from memory, as dates may be wrong. The event MUST match today's EXACT month and day — no lookahead, no nearby dates. If no verified event falls on today's exact date, return an empty array. Do NOT reuse an event from a previous day's digest.
  VERIFIED KOREA DATES (use ONLY these):
  {_verified_dates_line()}
- key_stat: a single striking statistic or number pulled directly from TODAY's articles — not from databases or historical data. Must come from a story in the current digest. IMPORTANT: This stat MUST be different every day — do not repeat the same stat from the previous digest. Pick a FRESH number from today's unique news. Object with: number (the stat, e.g. "$2.3B", "53%", "12"), label (what it measures, under 60 chars), context (1 sentence explaining why it matters today), source (which article it came from). It must be a measure a policymaker tracks (trade, defense, sanctions, polling, markets); not counts of seized devices, injuries, durations or names. null if none.
- imagery_report: Only satellite-imagery analysis published within 48 hours in today's input; a finding already in RECENT COVERAGE, a bridge opening or a policy essay is not an imagery report; for those, return null. Otherwise (AEI, 38North, CSIS Beyond Parallel, Planet Labs) return an object with: source (e.g. "AEI / 38North"), date (e.g. "Mar 18-19"), label (e.g. "New imagery reports"), headline (main finding), body (2-3 sentences), source_links (array of {{label, url}} for each source cited), bp_location_ids (array of strings identifying which BP locations are affected, e.g. ["YBGN-ENR (Active/Expanding)", "THAAD-SNGJ (Active/Drawdown)"]). Return null if no imagery analysis today.
  SATELLITE IMAGERY AS STANDALONE NEWS: When a satellite imagery article about North Korea is published (from ANY source — 38North, AEI, Beyond Parallel, Planet Labs, news wires citing commercial imagery), it MUST ALSO appear as a standalone story in top_stories or overnight_items — not only in imagery_report/bp_locations. Satellite imagery revealing DPRK facility changes (construction, testing prep, reactor activity, launch pad modifications, troop movements) is inherently newsworthy. Place it in imagery_report AND in top_stories (if it's one of the day's biggest developments) or overnight_items (otherwise). The top_stories/overnight entry should summarize the imagery findings as news; the imagery_report provides the technical detail and source links. This is an exception to the normal no-duplication rule — satellite imagery gets DUAL placement.
- bp_locations: array of 11 monitored location status objects. GROUNDING RULE: If today's articles contain a specific report about a facility (satellite imagery analysis, think tank report, news article), update that facility's status and note from the article. If NO article mentions a facility today, CARRY FORWARD the last known status, note, direction, and last_source_date from the BP LOCATIONS HISTORY tracker data provided in this prompt VERBATIM — copy the tracker's note word-for-word. NEVER replace a substantive tracker note with "No new reporting" — that erases valuable context for readers. The tracker's existing note IS the most recent known status. Each: name, status (normal/activity/elevated/alert — from today's report OR carried forward from tracker), note (1-2 sentences — from today's report if available, otherwise COPY the tracker's note verbatim — do NOT summarize or replace it), last_source_date (date of the source report — from today's article if updating, or carried forward from tracker history), direction (string: "up"/"down"/"" — from today's report or carried forward from tracker). Locations: Yongbyon Nuclear Complex, Sinpo South Shipyard, THAAD Site — Seongju County, Sohae Satellite Launch Station, Punggye-ri Nuclear Test Site, Tumangang–Khasan (NK-Russia border), Sinuiju–Dandong (NK-China border), Rason SEZ, Yellow Sea NLL (Northern Limit Line — inter-Korean maritime boundary in northern Yellow Sea; monitor for naval clashes, patrol incursions, fishing boat incidents near the five West Sea islands), Yellow Sea PMZ (Provisional Measures Zone — Korea-China joint fisheries zone in central-southern Yellow Sea, established under 2001 Korea-China Fisheries Agreement; monitor for illegal Chinese fishing, quota violations, coast guard enforcement incidents), Vostochny/Dunai (Russian Far East — Vostochny Cosmodrome in Amur Oblast is site of Sep 2023 Kim-Putin summit and NK-Russia space cooperation; Dunai/Fokino in Primorsky Krai is Pacific Fleet area near maritime logistics routes for NK-Russia transfers; monitor for labor deployments, military cargo staging, ship transfers).
- rok_government: array of ROK ministry/agency actions from today's news (Presidential Office, MOFA, MND, MOU, MOTIE, NIS, FSC, MOJ — see system prompt for full list). Each: ministry (English name, e.g. "Blue House / President's Office", "Ministry of Foreign Affairs", "Ministry of National Defense"), official (name of the official who acted/spoke, e.g. "FM Cho Hyun"), action (1-line headline), detail (1-2 sentences), url (MUST be a real URL from the input data: the ministry's own document when one is in the input, otherwise the best news report), source_label (short label for that link: the ministry, e.g. "MOFA", "MND", "Unification Ministry", when url is the government's own page; otherwise the outlet in English, e.g. "Yonhap", "Newsis"), secondary_url (optional: when url is the ministry's own document and a news report in the input covers the same action, that report's exact URL; never the same URL as url, and omit it when url is already a news report), secondary_label (the outlet of secondary_url, in English). Include only substantive policy actions — meetings, statements, personnel changes, policy announcements. This section renders as a 2-column card grid showing the full ROK government posture.
- calendar_watch: upcoming events relevant to Korea policy, drawn from TODAY'S REPORTING. AIM FOR 4-6 ITEMS in the next 14 days when the articles date that many, but NEVER PAD: two real dated events beat five with one invented, and a short list is correct on a day the articles date little. Each item: month ("Oct"), day (integer; first day of a range), headline (under 12 words), detail (one sentence), source (the outlet), url (the exact URL of the article that states the date; required, an item without one is removed). The headline names the event exactly as its article names it; never merge two events into one name (on 28 October a Unification Ministry seminar in Tokyo was headed "Korea-Mekong Business Forum Japan seminar"). Only events a US Korea-policy official would act on; never sports fixtures, entertainment, stamps or local events, and never an anniversary from the CSIS databases.
  WHAT TO LOOK FOR, in this order: (a) scheduled decisions: a BOK rate decision, a court ruling or verdict, a sentencing; (b) summits, state visits and ministerial meetings (APEC, G20, a bilateral visit); (c) National Assembly votes, plenary sessions and national audit milestones; (d) data releases: export figures, inflation, GDP, the Friday Gallup Korea poll; (e) military exercises and deployments. NO ANNIVERSARIES: never list an anniversary, commemoration or memorial day, even one an article mentions; they are removed after you return. A line such as "the BOK rate decision is due this week" is a lead, not an entry: look through all of today's articles for one that names the day, and list it only if one does. A weekday stated in an article ("on Thursday") counts as a date, read against that article's own publication date. "This week", "next month", "early November", "later this month" or "soon" never do: never turn one into a day (on 28 October "a ministerial in Washington next month" was listed as November 1, a date no article gave).
  SOURCE-OR-SKIP applies to every item: the source field names the article that states the date. An event with no stated day ("November", "after the midterms") does not go here. Fixed observances (holidays, founding days, treaty anniversaries) are added automatically after you return and you should NOT spend slots on them: your job here is the dated thing a reader would not know to look up. Scan today's articles for a date attached to an event — a summit or bilateral meeting, an Assembly vote or hearing, a court date, a policy or tariff deadline, a scheduled launch, exercise or deployment, a BOK rate decision, a data release, a nomination hearing, a trial verdict. If today's articles name a date, it belongs here. NEVER invent or recall a date: every item must trace to a date stated in today's articles or the verified reference data in this prompt. An empty array is correct when today's reporting names no upcoming date.
  DATE DISCIPLINE (this section has produced past-dated entries before):
  (1) Compare every candidate date against TODAY'S DATE at the top of this prompt. If the date has already passed, it is not upcoming — drop it. Never carry a past event forward by assuming next year's date.
  (2) The primary source is today's articles. If an article states a date, use it and cite the article.
  (3) The list below is the recurring calendar only — fixed anniversaries and annual events that recur every year. Use an entry ONLY when its date falls in the next 14-30 days from today. Compute the year yourself from today's date; the list gives month and day.
  (4) Do NOT date a BOK rate decision, a summit, an exercise, a session or a deadline from memory. Those move. Use them only when today's articles carry the date.
  RECURRING KOREA CALENDAR (month and day; year is whichever is next):
  Jan 1: Kim Jong Un New Year message / plenum readout.
  Feb 16: Kim Jong Il birthday (Day of the Shining Star) — DPRK national holiday.
  Mar: Freedom Shield — annual US-ROK combined exercise. Expect DPRK rhetorical escalation.
  Apr 15: Kim Il Sung birthday (Day of the Sun) — largest DPRK anniversary; parades possible.
  Jun 6: ROK Memorial Day (현충일).
  Jun 25: Korean War outbreak anniversary (1950).
  Jul 27: Korean War armistice anniversary (1953) — DPRK marks it as Victory Day.
  Aug 15: Korean Liberation Day (광복절) — ROK presidential address, politically significant.
  Aug: Ulchi Freedom Shield — annual US-ROK combined exercise, typically mid-August.
  Sep 9: DPRK founding day — parades and tests historically cluster here.
  Oct 3: ROK National Foundation Day (개천절). Oct 9: Hangul Day (한글날).
  Oct 10: DPRK Workers' Party founding day — historically accompanied by military displays.
  Dec 17: Kim Jong Il death anniversary — mourning period, reduced KCNA output.
  Recurring: IAEA Board of Governors meets Mar, Jun, Sep and Nov — DPRK nuclear agenda item.
  Recurring: UN General Assembly First Committee (disarmament) meets Oct-Nov annually.
  Recurring: ROK National Assembly regular session runs Sep to early Dec, with the national audit (국정감사) in October and the budget vote in early December.
  Recurring: Freedom Shield exercise typically held in spring (Mar-Apr); Ulchi Freedom Shield in August.
- rok_assembly: array of ROK National Assembly activity from today's news — committee hearings, bills, votes related to defense/foreign affairs/unification/intelligence. Each: committee, action (1 line), detail (1-2 sentences). Empty array if no relevant activity.
- overnight_items: 6-8 items (MIN 6, MAX 8). This is the scan list: what broke overnight that a reader should know happened, at a glance. It is NOT a second Top Stories, and it is the section that carries breadth now that the feed is much wider.
  Each: url, source, category_tag (as in top_stories), signal_type (as in top_stories), headline, body_text.
  body_text here is ONE short clause of at most 12 words — the single fact that makes the headline worth a glance ("Commissioning set for November", "Third summons this month"). If the headline already says it, use an empty string. Never two sentences: anything needing two sentences belongs in top_stories.
  SOURCE DIVERSITY — MANDATORY: no single source more than 3 times. If you have 8 Yonhap items, keep the 3 best and fill the rest from other outlets.
- top_stories: 2-4 biggest HARD NEWS stories of the day — aim for 3 on a typical day, 2 on genuinely slow days, 4 when multiple major stories compete. the stories generating the most noise, traction, and attention in Korea policy circles. These must be original reporting from wire services (Reuters, AP, AFP), correspondents (WSJ, NYT, WaPo, FT), Korean dailies (Yonhap, Korea Herald, Chosun, JoongAng), or government sources — NOT op-eds, analysis, think tank commentary, or publications like The Diplomat, Foreign Affairs, Brookings, etc. Pick the stories a Korea desk officer would be briefing their boss on first thing in the morning.
  TOPIC DIVERSITY — MANDATORY: Each top story MUST cover a DIFFERENT topic. If two articles are about the same subject (e.g. two stories about a BOK governor nominee, or two stories about the same military exercise), pick the BEST one and move the other to overnight_items or also_today. Aim to span different domains — e.g. one security/alliance story, one economic/policy story, one DPRK or regional story. Good mix examples: (1) US-Korea alliance update, (2) BOK policy move, (3) DPRK provocation; or (1) trade deal development, (2) ROK defense procurement, (3) inter-Korean diplomacy. Never run two stories on the same person, institution, or event.
  Each: url, source, category_tag (use only: DPRK, US-Korea, NK-Russia-China, ROK Politics, ROK Economy, Technology, Business, Energy, Japan-Korea, China-Korea, Trilateral — US-Korea only when a US government body, US official or US company is a party; never "Security" or "ROK Policy"), signal_type (ESCALATION only for a DPRK launch, test, firing, incursion or explicit threat of force reported today; otherwise DEVELOPMENT, CONFIRMATION or CONTEXT), headline, body (MAX 3 sentences, aim for 2 — lead with the key facts: who, what, when, specific numbers. Add one beat of factual context. Do NOT interpret — state facts. Keep it TIGHT — no more than 3 sentences), src_line
- also_today: up to 6 remaining articles worth a policy reader's glance (MAX 6), INCLUDING Technology/Business/Energy stories. Each: url, source, category (one of: DPRK, US-Korea, NK-Russia-China, ROK Politics, ROK Economy, Technology, Business, Energy, Japan-Korea, China-Korea, Trilateral), signal_type (as in top_stories), headline, body_text (1-2 sentences)
- us_korea_deals: US-Korea trade and investment deals. Object with five keys. IMPORTANT — NO REPETITION across sub-sections: tariff rates belong ONLY in tariff_tracker (do not repeat rates in trade_policy). Investment totals belong ONLY in investment_package (do not restate in deals). trade_policy covers non-tariff policy actions only. Each fact appears exactly once.
  - state_of_play: 2-3 SHORT sentences, each under 20 words, plain language. Where the US-Korea trade relationship stands right now. Lead with what a reader must know today, then the standing position.
    NEVER write one long sentence chained with semicolons. This shipped and was unreadable: "Seoul faces no baseline reciprocal tariff since Section 122 expired Jul 24; steel/aluminum at 50% Section 232 and autos at 15% remain active; Section 301 is now the primary prospective tariff vehicle; the $350B investment pledge has no official drawdown figure." Four clauses, one breath, no hierarchy.
    Write it as separate sentences instead: "Steel and aluminum stay at 50% and autos at 15%, both under Section 232. The Section 122 surcharge expired 24 July, so there is no baseline reciprocal tariff. Section 301 is now the likely vehicle for any new measure."
    Spell out an abbreviation on first use and expand a bare statute number into what it does.
  - investment_package: status of the ROK-US $350B investment PLEDGE — a government-level commitment, NOT a sum of corporate deals (see US-KOREA INVESTMENT TRACKER above; do NOT conflate ordinary corporate US-investment announcements with pledge fulfillment). Object with: total_pledged (string, "$350B"); announced_to_date (string or null — an OFFICIAL Strategic Investment Corporation drawdown/commitment figure ONLY; set null if none has been reported, which is currently the case); pct_fulfilled (integer or null — OFFICIAL only; null if no official drawdown figure); known_deals (array — projects OFFICIALLY attributed to the $350B fund. Carry forward every SELECTED project from the SELECTED PROJECTS list in the tracker above, and add any new one today's articles report from an official source. Each: company (the project, e.g. "Encinal gas-fired power plant"), sector (short, e.g. "Energy - Texas, 6.3 GW"), value (as reported, e.g. "$22.3B"). Include only SELECTED projects — a project still described as planned or awaiting US consultation goes in latest_update, not here, because this list renders under "Selected Projects" and a planned one would read as chosen. Never put ordinary corporate announcements here; those belong in investment_ledger); note (1 short sentence on the pledge's structure/status, e.g. "$150B shipbuilding, $200B strategic sectors, $100B energy purchases; no official drawdown figure reported to date"); latest_update (SHORT phrase, only if there is genuine official progress — else omit). Default state: announced_to_date=null, pct_fulfilled=null — a selected project is NOT a drawdown, so these two stay null until an official Strategic Investment Corporation figure is reported. known_deals is no longer empty by default: as of 22 Sep 2026 it carries the Encinal project. Leave fulfillment unfilled rather than inventing it.
  - investment_ledger: bilateral Korea-US CORPORATE investment flows, tracked SEPARATELY from the $350B pledge (do NOT conflate). Array — carry forward EVERY entry in the US-KOREA INVESTMENT LEDGER reference above, and ADD any new deal reported in today's articles. Each entry: entity (lead firm), counterparty (other party, or null), value (string exactly as reported — "$26B", ">$500B", "undisclosed", "3.3 mtpa/yr"), direction (EXACTLY one of "rok_to_us", "us_to_rok", "partnership"), sector (short), status (EXACTLY one of "binding", "loi", "mou", "announced"), date (short, e.g. "Oct 2025"), note (optional short clause). Do NOT sum the values into any total. Keep directions accurate: Korean firms buying/building in the US = rok_to_us; US firms building/investing in Korea = us_to_rok; chip-supply or joint platforms = partnership.
  - trade_policy: STANDING WATCH of ongoing NON-TARIFF US measures affecting South Korea (MAX 6) — this is background/reference status, NOT "new this week" news (it renders under a "Trade Policy Watch" heading). Do NOT repeat tariff rates already shown in tariff_tracker. Focus on: Section 301 investigations, export controls, CFIUS reviews, ITC cases, trade negotiation rounds. Each: item, agency, detail (1 sentence — current status with dates/deadlines), status (ACTIVE/PENDING/RISK/MONITOR), url (link to the most recent authoritative source — Federal Register notice, USTR announcement, Reuters/AP report; REQUIRED — if no sourced URL exists, omit the item rather than fabricate a link). ONLY include measures that are STILL IN EFFECT: if a measure has EXPIRED, lapsed, concluded, or been terminated, OMIT it entirely (do not list it with a past-tense note). Keep each detail current — do not carry forward a stale status if today's articles show it has changed.
    See TRADE & TARIFF BASELINES section above for baseline entries, tariff rates, and sector rates.
  - tariff_tracker: current US tariff rates on South Korean goods — this is the SINGLE authoritative source for all tariff rates (do not duplicate in trade_policy). Object with:
    - headline_rate: JUST the rate figure and nothing else — a short string like "10%" or "25%" (see TRADE & TARIFF BASELINES below). This is displayed as a large headline number, so it MUST NOT contain any words, parentheses, dates, or explanation. Put all context (Section 122 expiry, legal authority, etc.) in headline_note, never in headline_rate.
    - headline_status: EXACTLY ONE of these words — ACTIVE, EXPIRED, PAUSED, NEGOTIATING, REDUCED, PENDING. This is a short status LABEL, not a sentence. Do NOT put explanations, dates, or clauses here (e.g. NOT "(Section 122 — expired Jul 24 2026; Section 301 now primary legal vehicle)"). Any such context belongs in headline_note.
    - headline_note: 1 SHORT sentence (max ~15 words) summarizing the current tariff posture, including any status context (e.g. "Section 122 surcharge expired Jul 24; Section 301 now the primary vehicle").
    - sector_rates: array of sector-specific rates. IMPORTANT — break out Section 232 tariffs by sector. Each with: sector, rate, authority, status, note (1 sentence). See TRADE & TARIFF BASELINES below for baseline sector rates.
    - section_122_surcharge: SHORT string (≤10 words), not a sentence — see TRADE & TARIFF BASELINES below for baseline value
    - last_change: date + description of most recent change
    - next_trigger: SHORT string (≤12 words) or null — the next UPCOMING (future) deadline/event, never a past date. See TRADE & TARIFF BASELINES below for baseline value.
  - deals: array of NEW deals announced TODAY that DIRECTLY involve both the United States and South Korea. Each: url, source, headline, value (or null), sector, parties, detail (1 sentence). Empty array if no new deals.
    STRICT FILTER: Only include deals where BOTH parties are US and Korean entities, or where a Korean company is investing IN the United States, or where a US policy directly affects Korean trade. Do NOT include Korean company deals with non-US countries (e.g. Oceania, Middle East, EU, Japan). A Samsung Heavy order for an Oceanian shipper is NOT a US-Korea deal. A Hyundai contract with a German automaker is NOT a US-Korea deal. When in doubt, leave it out — this section is specifically for the US-Korea bilateral trade relationship.
    See US-KOREA INVESTMENT TRACKER section above for WH tracker entries and pre-calculated totals.
- business_economy: array of up to 6 Korea-related business and economic news items from today (MAX 6 — pick the most policy-relevant). Focus on: major conglomerates (Samsung, SK, Hyundai, LG, Hanwha, Lotte, POSCO, Doosan), earnings/revenue, M&A, factory openings/closures, supply chain moves, export/import data, GDP/inflation/employment figures, BOK rate decisions, stock market moves, real estate, startup/venture capital. TOPIC DIVERSITY — MANDATORY: Each business_economy item MUST cover a DIFFERENT topic. If multiple articles cover the same company announcement, earnings report, or economic data release from different sources, pick the BEST one and drop the duplicate. Same company + same subject = same topic (e.g. "Hyundai EV sales up 30%" and "Hyundai reports record EV deliveries" are the SAME topic). Each: url, source, headline, body_text (1-2 sentences — state the facts with specific numbers, then add one factual connection to a policy context if obvious: e.g. "Second US plant; cumulative ROK EV investment in US now $12.4B"), companies (array of company names involved, e.g. ["Samsung Electronics", "SK Hynix"]), sector (tech/auto/energy/finance/manufacturing/real-estate/macro). Prioritize stories with policy implications over routine earnings — if you have more than 6 qualifying stories, drop the least policy-relevant ones.
- northeast_asia: array of 0-5 items (MAX 5) covering Japan-Korea, China-Korea, Russia-Korea, and US-ROK-Japan trilateral developments from today's news. Include a country only when today's reporting has a story about Korea's relations with it. A third country is never Russia-Korea.
  GEOGRAPHIC SCOPE — STRICT: This section covers ONLY Korea's relations with Japan, China, Russia, Taiwan, and Mongolia, plus US-ROK-Japan trilateral items. Korea's relations with ANY other country or region (Malaysia, Vietnam, ASEAN, India, EU, Middle East, Africa, Latin America, Oceania) do NOT belong here — route those to korea_world (Korea and the World). A Seoul–Kuala Lumpur nuclear cooperation story is NOT Northeast Asia. Never force a story into this section by mislabeling its category. Each: url, source, headline, body_text (1-2 sentences — facts first, then one beat of context), category (one of: japan-history, trilateral, gsomia, japan-trade, japan-diplomatic, japan-defense, territorial, thaad-retaliation, china-coercion, rare-earth, china-diplomatic, china-military, china-trade, china-opinion, russia-weapons, russia-diplomatic, russia-labor, russia-sanctions, russia-military), is_reaction_source (boolean — true if from Global Times, Xinhua, People's Daily, China Daily, TASS; false otherwise), region_tag ("Japan-Korea" or "China-Korea" or "Trilateral" or "Russia-Korea" — used for visual grouping). Russia-Korea items here are for bilateral diplomatic/economic stories; NK-Russia weapons/cooperation stories belong in top_stories or overnight_items with NK-Russia-China category. Empty array if no relevant stories today. Do NOT duplicate items already in top_stories or overnight_items.
- public_sentiment: standing dashboard of Korean public opinion polling — ALL metrics MUST come from the SAME Gallup Korea weekly poll (same survey date). Do NOT mix dates across metrics. Object with:
  - presidential_approval: object with value (percentage as string, e.g. "64%"), trend (up/down/stable), source ("Gallup Korea"), last_updated (date string, e.g. "May 19-21, 2026"). Never take approval from a different pollster than the party figures; Realmeter goes nowhere in this object. IMPORTANT — HARD BASELINE: The latest confirmed Gallup Korea figures are from {bl_poll}, surveyed {bl_dates}: {bl_appr} approval, DP {bl_dp}, PPP {bl_ppp}, independents {bl_ind}. Use these EXACT numbers. Do NOT change ANY polling number unless a TODAY's source article explicitly reports a NEWER Gallup Korea weekly poll with different figures AND you can cite the specific article. Changing a polling number without a sourced article is a fabrication. When in doubt, carry forward {bl_appr}/{bl_dp}/{bl_ppp}/{bl_ind}. Never mix poll dates. Gallup Korea releases weekly on Fridays — actively check today's articles for a newer poll.
  - party_ruling: object with value (percentage as string, e.g. "45%"), party (English name, e.g. "Democratic Party"), trend (up/down/stable), source, last_updated. MUST use the same Gallup Korea poll date as presidential_approval.
  - party_opposition: object with value (percentage as string, e.g. "22%"), party (English name, e.g. "People Power Party"), trend (up/down/stable), source, last_updated. MUST use the same Gallup Korea poll date as presidential_approval.
  - party_independent: object with value (percentage as string, e.g. "26%"), trend (up/down/stable), source, last_updated. No party preference / independents (무당층) from the same Gallup Korea weekly poll. MUST use the same poll date. This is the swing voter share — when it spikes, it signals disillusionment with both major parties.
  - gallup_spotlight: object or null. The latest Gallup Korea weekly special-topic finding (each weekly poll covers a rotating social/policy issue beyond standard approval numbers). Object with: topic (short label, e.g. "Juvenile Crime Age Limit"), finding (1 sentence summarizing the key result with a number, e.g. "68% of respondents support lowering the juvenile offender age threshold from 14 to 12"), poll_date (date string). The collector provides a raw headline in gallup_spotlight.headline — rewrite it into a clean English topic + finding sentence. null if no special topic was collected. If the collected headline is the topline approval or party figures, return null: those already appear above.
  - discourse_flag: string or null. Flag any active protests, viral social media events, or public discourse spikes related to US-Korea, China-Korea, or Japan-Korea relations (e.g. "Anti-US protest at Yongsan — 3,000 attended", "Naver trending: #NoJapan revival over Fukushima water"). null if nothing notable.
  If no polling data is available in today's articles for any metric, set its value to null and note "No recent data" in last_updated.
- rok_personnel: array of ROK government personnel changes from today's news — ministerial appointments, cabinet reshuffles, ambassador nominations, military command changes, senior civil service appointments, resignations, dismissals. Also include US personnel changes directly relevant to Korea policy (e.g. US Ambassador to Seoul, State Dept Korea desk, USFK command). Each: position (title being filled/vacated), name (person appointed/departing), action (appointed/resigned/dismissed/nominated/confirmed), detail (1-2 sentences on context and significance), predecessor (name of previous holder, if relevant). Empty array if no personnel changes today.
  ACTUAL CHANGE ONLY — NOT ROUTINE ACTIVITY: This section is EXCLUSIVELY for a personnel MOVE that HAPPENED (was announced) in today's articles — someone newly appointed, nominated, confirmed, resigned, or dismissed TODAY. A sitting official making a statement, announcing a policy, giving a speech, attending a meeting, or otherwise doing their existing job is NOT a personnel change and MUST NOT appear here (that belongs in social_statements or the relevant news section). Before adding an entry, verify today's article explicitly reports the appointment/departure event itself — not merely that the person holds the office. Example of what to EXCLUDE: "Unification Minister Chung Dong-young announced a new North Korea policy" — Chung already holds the post; his statement is not an appointment. Only include him here if today's article reports he was just appointed/replaced. When the person has held the role since before today, do NOT list them with action "appointed."
  NAME EXTRACTION — READ THE ARTICLE CAREFULLY: The appointee's name is almost always in the source article — often in the headline itself. Extract it. Placeholder values like "Not named in source", "Unnamed", "Unknown", or "TBD" are FORBIDDEN in the name field. If, after carefully re-reading the article title and summary, the name genuinely does not appear anywhere, OMIT the entire entry — a personnel entry without a name is useless to readers and will be stripped by validation anyway. The same applies to predecessor: if unknown, set it to null, never a placeholder string.
- social_statements: 0-3 notable statements from TODAY's ARTICLES (MAX 3) by government officials, senior policymakers, or military leaders.
  LEADERS' WORDS — FIRST CLAIM ON THIS SECTION: when today's articles carry a direct, policy-relevant quote by President Lee Jae-myung or President Donald Trump about Korea, the alliance, the DPRK, trade or the region, include it here: at most ONE per leader, the strongest one, with who ("Lee Jae-myung" / "Donald Trump"), quote_text copied VERBATIM from the source article (an English article's words exactly; a Korean article's quoted words translated faithfully, nothing added), source (the outlet), context (where and when it was said and on what, from that article, under 15 words) and url (that article). The brief prints the context under the quote, so a reader knows the occasion. Kim Jong Un's words go in kcna_delta.key_quotes, not here. Only words inside quotation marks in the source count: a paraphrase ("Lee said he would...") is NOT a quote and must not be turned into one. If no article quotes a leader directly, leave the leader out; an empty section is correct. The remaining slots follow the priority below.
  Prioritize: ROK President, PPP leader Jang Dong-hyuk, ROK FM/DM, US SecState/SecDef/NSA, USFK Commander, UN officials, Japan PM/FM, DPRK officials (via KCNA). Pull direct quotes from today's articles. These are statements quoted in NEWS ARTICLES, separate from official_x_posts. ENGLISH ONLY: quote_text is always in English. A quote from a Korean-language article is translated faithfully into English (meaning exactly, nothing added or softened); never leave Korean script in quote_text, or the item is dropped before it reaches the reader. Never repeat a quote that appears in official_x_posts or a rok_government card. Skip anniversaries, commemorations, condolences and courtesy visits. An empty array is correct when nothing qualifies.
  ATTRIBUTION RULE: The quote MUST be a statement made BY the named person in their OFFICIAL CAPACITY on a policy-relevant topic. Do NOT attribute quotes to officials merely because they are mentioned in an article — the person must be the SPEAKER of the quote. A quote about drinking habits, personal anecdotes, or lifestyle topics does NOT qualify unless it has direct policy implications. If an article mentions a leader in passing but the quote is from someone else or is about a non-policy topic, do NOT include it.
  Each: avatar_initials (2 letters), who (name), handle_context (title/role),  quote_text (the direct quote: verbatim from an English article, a faithful English translation from a Korean one), source (the outlet that reported it, e.g. "Yonhap"), context (REQUIRED, under 15 words: where and when it was said and on what topic, taken from the source article, e.g. "At a cabinet meeting on Oct 21, on AI healthcare" or "Post on X, Oct 21". SOURCE-OR-SKIP: if the article does not say where it was said, give only the platform and date, e.g. "Remarks reported Oct 21"; never guess a venue, meeting or audience), analyst_note (1 sentence — factual context ONLY from today's source articles or the reference data in this prompt. State what decision/meeting this precedes ONLY if that event is mentioned in today's articles or the calendar_watch data. Do NOT claim "last time this language was used was [date]" from memory — if no sourced precedent exists, provide context from today's articles instead. No interpretation of what the speaker "signals" or "suggests"), badge_class (sb-p=policy, sb-r=security/red, sb-s=specialist/purple), url (link to source article where the statement was reported)
- official_x_posts: 0-5 noteworthy DIRECT posts drawn ONLY from the X SIGNALS block above, and ONLY from official/government/military accounts (the account IS the primary source for its own post). This is SEPARATE FROM and ADDITIONAL TO social_statements — populate BOTH: an official's X post goes here; a statement quoted in a news article goes in social_statements. If the same statement appears both as a news quote and an X post, put it in whichever is its actual source, not both. Each entry uses the SAME item shape as social_statements: avatar_initials (2 letters), who (the account's display name from the signal), handle_context (the @handle, e.g. "@FMChoHyun"), platform_date (@handle · date), quote_text (a faithful 1-2 sentence rendering of the post's actual text, in English — translate a Korean post faithfully and never leave Korean script; do NOT embellish or infer beyond it), analyst_note (1 sentence factual context from today's articles / reference data only), badge_class (sb-p/sb-r/sb-s), url (the x.com post URL from the signal). STRICT RULES: (1) policy/security/diplomacy relevant only — skip routine/ceremonial/personal posts. (2) Do NOT include any signal flagged [UNVERIFIED HANDLE]. (3) An official's OWN statement only — if a post makes a factual claim about external events, do NOT present it as fact; that needs an article (SOURCE-OR-SKIP). (4) Empty array if nothing qualifies. (5) Do NOT invent posts — every entry must map to an actual signal in the X SIGNALS block.
- opeds_today: the Analysis section — 0-4 Tier 2 pieces (MAX 4). Together with academic_today the section carries the best 3-5 pieces of the day, never more than 5 in total. MINIMUM 3: when the TIER 2 and TIER 3 blocks hold three or more recent pieces that qualify, the section carries at least three; two pieces on a day with eight unused reports is a failure. CSIS work (Korea Chair, Beyond Parallel, any csis.org piece on Korea) has first claim on a slot when it published. Fewer than three only when fewer qualify. Choose in this order: (1) think-tank reports and research (kind "report") that are primarily about Korea or that a Korea policy analyst needs today, by institution prestige (prestige A before B before C); (2) op-eds and essays (kind "oped") by notable authors: former officials, named scholars at a research institution, columnists of record at the NYT, WSJ, Washington Post, FT or Bloomberg, or the Korean dailies' senior columnists; an unsigned editorial counts only from a major paper. Never a news story mislabelled as analysis: kind "news", and any tier-1 article, does not go here. Fill the section from the reports first, then op-eds by named authors; an op-ed counts as fully as a report. Aim for four or five pieces whenever the blocks hold that many that qualify; one or two is a failure on a day the TIER 2 block holds several Korea pieces. RECENCY — HARD RULE: include ONLY pieces published in the last few days. Think-tank/analysis feeds (AEI, Brookings, CFR, etc.) surface evergreen back-catalog essays; if a piece reads as a general historical/thematic analysis with no recent news hook, or you cannot confirm it is recent, SKIP it. Never present an old think-tank essay (e.g. a 2008 AEI piece) as today's commentary — a stale analysis in a daily brief is an obvious credibility error.
- academic_today: 0-2 Tier 3 journal articles (MAX 2), ordered by journal_tier then score; they count toward the Analysis section's 5. Same RECENCY rule as opeds_today — only recently published papers; skip anything that may be an old back-catalog article.
- kcna_delta: the Tier 4 object
- timeline_candidates: list of urls, each the url of an NK-Russia cooperation story you placed in top_stories, overnight_items or also_today that belongs on the CSIS NK-Russia timeline. Empty array if none.
- capitol_hill: array of 0-4 items (MAX 4) — the US Congress on Korea, drawn ONLY from the CAPITOL HILL block above or a tier-1 article about Congress. Covers: bills and resolutions that mention Korea or the DPRK (sanctions, the alliance, the USFK troop floor in the NDAA, shipbuilding and MASGA, trade and tariffs, visas for Korean workers, North Korean human rights); committee hearings (House Foreign Affairs, Senate Foreign Relations, House and Senate Armed Services, Appropriations); CRS reports; letters and statements by members of Congress; Korea caucus news.
  Each: url, source, chamber ("House", "Senate", "Both" or null), category (EXACTLY one of: Legislation, Hearing, CRS Report, Letter, Statement, Caucus), bill (the bill or resolution number EXACTLY as the source writes it, e.g. "S. 2296" or "H.Res. 412" — null unless the source states it), headline, body_text (1-2 sentences, under 45 words: what the measure or member does, its status, and the Korea provision — stated as the source states it).
  SOURCE-OR-SKIP: an empty array is the right answer on most days. Never name a bill number, a sponsor, a vote count or a hearing date the source does not state. A member of Congress's party and state only if the source gives them. Do NOT fill this section from memory of what Congress is working on.
  NO OVERLAP: a story that is one of the day's top stories stays in top_stories and is not repeated here. Put a Congress story here rather than in overnight_items or also_today. A US nomination or confirmation for a Korea post goes in rok_personnel; tariff rates and trade measures already tracked go in us_korea_deals. Upcoming hearings are listed automatically from the committee schedules — do not add them to calendar_watch or here unless an article reports on them.
- korea_chair_podcasts: one item per episode in the KOREA CHAIR PODCASTS block, if there is one; otherwise an empty array. Each: episode_title (exactly as the block names it), guests (names and titles as the hosts introduce them; null if none), summary (two or three sentences on what was argued and by whom, from the transcript alone; report, do not praise or promote; no figure the transcript does not state), key_quote (one sentence a speaker said, copied word for word from the transcript; null if none fits), quote_speaker (who said it). English only.
- korea_world: array of 0-3 items (MAX 3) — Korea's relations BEYOND the United States and Northeast Asia, drawn from the KOREA AND THE WORLD block above or from tier 1. Covers: Europe, the EU and NATO (including the Poland arms deals); the Middle East and the Gulf; Southeast and South Asia; Africa, Latin America and Central Asia; Ukraine; the UN, IAEA, G20 and WTO; defense exports, nuclear-plant and overseas construction deals, and aid.
  Each: url, source, region (EXACTLY one of: Europe, Middle East, Southeast Asia, South Asia, Africa, Latin America, Central Asia, Ukraine, Oceania, Multilateral), category (EXACTLY one of: Defense exports, Nuclear & energy, Construction, Trade, Diplomacy, Aid, Multilateral), headline, body_text (1-2 sentences, under 45 words: who agreed or did what, with the value or quantity only if the source states it).
  SCOPE — STRICT: the US-Korea relationship belongs in us_korea_deals or the news sections; Japan, China, Russia, Taiwan, Mongolia and US-ROK-Japan trilateral belong in northeast_asia. This section is mainly South Korea's external relations. A North Korea story belongs here only when a third country or multilateral body is the actor (a UN resolution, a third government's sanctions); DPRK weapons, provocations and NK-Russia cooperation stay in top_stories or overnight_items. Overseas defense-export, nuclear-plant and construction deals go here rather than in business_economy. Empty array if nothing qualifies — never fill from memory.
PLACEMENT PRIORITY (highest wins): top_stories > overnight_items > northeast_asia > capitol_hill > korea_world > us_korea_deals > also_today. Each article appears in exactly ONE section — deduplicate by URL AND topic.
- story_count: total Tier 1 articles processed
Return ONLY valid JSON. No markdown fences, no preamble."""

# ─────────────────────────────────────────────────────────────────────────────
# MAIN DIGEST FUNCTION
# ─────────────────────────────────────────────────────────────────────────────
_TEXT_FIELDS = ("body", "body_text", "summary", "detail", "quote_text",
                "central_argument", "analyst_note", "action", "event",
                "relevance", "activity", "finding")


def _count_digest_words(digest: dict) -> int:
    """Count readable words across all text fields."""
    words = 0
    for mi in (digest.get("morning_memo") or []):
        if isinstance(mi, dict):
            # Count text values from dict, not JSON key names
            for v in mi.values():
                if isinstance(v, str):
                    words += len(v.split())
        elif isinstance(mi, str):
            words += len(mi.split())
    # Every section that reaches the page. The ministry actions, the trade
    # status, the calendar, the official posts and On This Day were all
    # missing, so this under-reported the brief while separately counting
    # so_what and pattern_note, which had been removed from it. The published
    # figure was wrong in both directions at once.
    for section_key in ("top_stories", "overnight_items", "also_today", "business_economy",
                         "opeds_today", "academic_today", "social_statements",
                         "northeast_asia", "capitol_hill", "korea_world", "korea_chair_podcasts",
                         "rok_government", "rok_assembly",
                         "rok_personnel", "calendar_watch", "official_x_posts",
                         "on_this_day", "bp_locations"):
        for item in (digest.get(section_key) or []):
            if not isinstance(item, dict):
                words += len(str(item).split())
                continue
            for field in _TEXT_FIELDS:
                val = item.get(field, "")
                if val:
                    words += len(str(val).split())
    kcna = digest.get("kcna_delta") or {}
    for field in ("bottom_line",):
        val = kcna.get(field, "")
        if val:
            words += len(str(val).split())
    for off in (kcna.get("senior_officials") or []):
        if isinstance(off, dict):
            words += len(str(off.get("activity", "")).split())
    for quote in (kcna.get("key_quotes") or []):
        if isinstance(quote, dict):
            words += len(str(quote.get("quote", "")).split())
    deals = digest.get("us_korea_deals") or {}
    words += len(str(deals.get("state_of_play", "")).split())
    return words


# Below this a draft is truncated or thin enough to regenerate. Well under the
# prompt's 1,700-2,000 band, because cleanup removes 10-25% of a draft before
# validation sees it, and a floor near the band forced regenerations of
# perfectly sendable briefs.
MIN_DIGEST_WORDS = 1300


def _check_content_minimums(digest: dict) -> list[str]:
    """Check hard content minimums. Returns list of failures (empty = pass)."""
    failures = []
    word_count = _count_digest_words(digest)
    if word_count < MIN_DIGEST_WORDS:
        failures.append(f"WORD COUNT: {word_count} words (hard minimum {MIN_DIGEST_WORDS})")
    top = len(digest.get("top_stories") or [])
    if top < 3:
        failures.append(f"TOP STORIES: {top} (minimum 3)")
    overnight = len(digest.get("overnight_items") or [])
    if overnight < 3:
        failures.append(f"OVERNIGHT ITEMS: {overnight} (minimum 3)")
    memo = len(digest.get("morning_memo") or [])
    if memo < 3:
        failures.append(f"MORNING MEMO: {memo} (minimum 3)")
    return failures


def _strip_fences(raw: str) -> str:
    """Remove markdown code fences if present.

    Handles: ```json ... ```, nested fences, multiple fence blocks,
    text before/after the fenced region, and partial/unclosed fences.
    """
    text = raw.strip()
    # Remove all ``` fence lines (opening with optional language tag, and closing)
    # This handles nested fences and multiple fence blocks
    text = re.sub(r'^```\w*\s*$', '', text, flags=re.MULTILINE)
    text = text.strip()
    # If there's still a leading ``` (inline, no newline), strip it
    if text.startswith("```"):
        text = re.sub(r'^```\w*', '', text, count=1)
    # Strip trailing ``` if present
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


def _robust_json_parse(raw: str) -> dict:
    """Try multiple strategies to extract valid JSON from Claude's response.

    Strategies (in order):
    1. Direct json.loads on stripped text
    2. Strip markdown fences and retry
    3. Find the first '{' and last '}' and parse that substring
    4. Raise with a clear error showing the first 200 chars
    """
    text = raw.strip()

    # Strategy 1: direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Strategy 2: strip markdown fences
    stripped = _strip_fences(text)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    # Strategy 3: find outermost { ... } substring
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace:last_brace + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass

    # All strategies failed — raise with diagnostic info
    preview = text[:200]
    raise json.JSONDecodeError(
        f"All JSON extraction strategies failed. Response starts with: {preview!r}",
        text, 0
    )


FAST_MODEL = "claude-sonnet-4-6"
PRIMARY_MODEL = "claude-opus-4-8"

# $/M tokens (input, output). Cache writes bill at 1.25x the input rate,
# cache reads at 0.10x. Update when models change.
MODEL_PRICING = {
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-opus-4-8": (5.00, 25.00),
}

# Per-call usage accumulated across the run; run.py rolls this into
# metrics.jsonl so cost_report.py can produce real monthly numbers.
_RUN_USAGE: list[dict] = []


def _record_usage(model: str, usage) -> float:
    """Log one API call's token usage. Returns estimated cost in USD."""
    in_rate, out_rate = MODEL_PRICING.get(model, (5.00, 25.00))
    input_toks = usage.input_tokens
    output_toks = usage.output_tokens
    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
    cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cost = (input_toks * in_rate
            + cache_write * in_rate * 1.25
            + cache_read * in_rate * 0.10
            + output_toks * out_rate) / 1_000_000
    _RUN_USAGE.append({
        "model": model,
        "input_tokens": input_toks,
        "output_tokens": output_toks,
        "cache_write_tokens": cache_write,
        "cache_read_tokens": cache_read,
        "est_cost_usd": round(cost, 4),
    })
    return cost


def get_run_usage() -> dict:
    """Aggregate usage across all API calls this run, for metrics.jsonl."""
    return {
        "api_calls": len(_RUN_USAGE),
        "input_tokens": sum(u["input_tokens"] for u in _RUN_USAGE),
        "output_tokens": sum(u["output_tokens"] for u in _RUN_USAGE),
        "cache_write_tokens": sum(u["cache_write_tokens"] for u in _RUN_USAGE),
        "cache_read_tokens": sum(u["cache_read_tokens"] for u in _RUN_USAGE),
        "est_cost_usd": round(sum(u["est_cost_usd"] for u in _RUN_USAGE), 4),
    }


def _stream_claude(client, messages: list, max_tokens: int = 32000,
                    _retries: int = 3, model: str | None = None) -> dict:
    """Stream a Claude API call and return parsed digest dict.

    Retries on transient connection errors (e.g. peer dropped mid-stream).
    """
    use_model = model or PRIMARY_MODEL
    model_label = use_model.split("-")[1]  # "opus" or "sonnet"

    for attempt in range(_retries):
        try:
            t0 = time.time()
            collected = []
            with client.messages.stream(
                model=use_model,
                max_tokens=max_tokens,
                system=[{
                    "type": "text",
                    "text": SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                }],
                messages=messages,
            ) as stream:
                for text in stream.text_stream:
                    collected.append(text)
            response = stream.get_final_message()
            if response.stop_reason == "max_tokens":
                print(f"  ⚠  Response truncated (hit {response.usage.output_tokens} tokens)")
            elapsed = time.time() - t0
            raw_text = "".join(collected)
            if not raw_text.strip():
                raise ValueError("Empty response from Claude API")
            cache_read = getattr(response.usage, 'cache_read_input_tokens', 0) or 0
            cache_create = getattr(response.usage, 'cache_creation_input_tokens', 0) or 0
            cache_info = ""
            if cache_read:
                cache_info = f" / {cache_read} cache-hit"
            elif cache_create:
                cache_info = f" / {cache_create} cache-write"
            call_cost = _record_usage(use_model, response.usage)
            print(f"    ⏱  {model_label} call: {elapsed:.0f}s "
                  f"({response.usage.input_tokens} in / {response.usage.output_tokens} out{cache_info}"
                  f" / ${call_cost:.3f})")
            return _robust_json_parse(raw_text)
        except _RETRYABLE_API_ERRORS as e:
            if attempt < _retries - 1:
                wait = 5 * (attempt + 1)
                print(f"  ⚠  Stream interrupted ({e.__class__.__name__}), retrying in {wait}s...")
                time.sleep(wait)
            else:
                raise


def _call_claude(client, user_prompt: str, max_tokens: int = 32000,
                  model: str | None = None) -> dict:
    """Single Claude API call. Returns parsed digest dict."""
    return _stream_claude(client, [{"role": "user", "content": user_prompt}],
                          max_tokens, model=model)


def generate_digest(payload: dict, db_context: str = "",
                    recent_coverage: str = "") -> dict:
    """Call Claude and return structured digest JSON. Retries on failure and enforces content minimums."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY environment variable. Set it before running.")
    client = anthropic.Anthropic(api_key=api_key)
    from zoneinfo import ZoneInfo
    date_str = datetime.now(ZoneInfo("America/New_York")).strftime("%A, %B %-d, %Y")
    user_prompt = build_user_prompt(payload, date_str, db_context=db_context,
                                    recent_coverage=recent_coverage)
    total_articles = sum(len(v) for k, v in payload.items() if isinstance(v, list))
    print(f"\n🤖  Generating digest ({total_articles} articles → Claude)...")

    MAX_ATTEMPTS = 4
    digest = None
    best_digest = None
    best_word_count = 0
    content_failures = []

    for attempt in range(MAX_ATTEMPTS):
        try:
            # Use Sonnet for initial generation, Opus for expansion retries
            retry_model = FAST_MODEL if attempt == 0 else PRIMARY_MODEL
            if attempt == 0 or digest is None:
                # First attempt, or previous attempt failed to produce any output
                digest = _call_claude(client, user_prompt, model=retry_model)
            else:
                # Re-prompt with the previous output + specific expansion instructions
                # The floor is MIN_DIGEST_WORDS; this once said 1000, so a draft was
                # told it was "0 words short" of a minimum it had already passed.
                word_deficit = max(0, MIN_DIGEST_WORDS - _count_digest_words(digest))
                expansion_prompt = (
                    f"Your previous digest output failed content minimums:\n"
                    + "\n".join(f"  • {f}" for f in content_failures)
                    + f"\n\nYou are ~{word_deficit} words short of the {MIN_DIGEST_WORDS}-word minimum.\n"
                    + "\nHere is your previous output:\n"
                    + json.dumps(digest, ensure_ascii=False)[:8000]
                    + "\n\nRevise and return a COMPLETE updated digest JSON that fixes ALL failures above. "
                    "Specifically:\n"
                    f"- WORD COUNT: The digest MUST reach at least {MIN_DIGEST_WORDS} words across all text fields. "
                    "Each top_stories body must be 60-80 words (2-3 dense sentences). "
                    "Each overnight_items body_text must be 50-70 words. "
                    "Each business_economy/northeast_asia/also_today item must be 40-60 words. "
                    f"Add MORE items from the available articles to reach {MIN_DIGEST_WORDS}+ words — do not inflate existing bodies with filler.\n"
                    "- TOP STORIES: Include at least 3 stories. Pull from the available articles.\n"
                    "- OVERNIGHT ITEMS: Include at least 3 items (max 6).\n"
                    "- MORNING MEMO: Include exactly 3 items.\n"
                    "Return ONLY valid JSON."
                )
                digest = _stream_claude(client, [
                    {"role": "user", "content": user_prompt + "\n\n---\n\n" + expansion_prompt}
                ], model=retry_model)

            # Ensure market data from collector is preserved
            if payload.get("market_indicators") and not digest.get("market_indicators"):
                digest["market_indicators"] = payload["market_indicators"]

            # Track the best result across attempts
            word_count = _count_digest_words(digest)
            if word_count > best_word_count:
                best_digest = json.loads(json.dumps(digest))  # deep copy
                best_word_count = word_count

            # Check content minimums
            content_failures = _check_content_minimums(digest)
            top_count = len(digest.get("top_stories") or [])
            overnight_count = len(digest.get("overnight_items") or [])

            if content_failures and attempt < MAX_ATTEMPTS - 1:
                print(f"  ⚠  Attempt {attempt + 1}: content too thin (~{word_count} words, "
                      f"{top_count} top stories, {overnight_count} overnight) — retrying with expansion prompt")
                time.sleep(2)
                continue

            if content_failures:
                # Use the best result across all attempts
                if best_digest and best_word_count > word_count:
                    print(f"  ⚠  Final attempt (~{word_count} words) — using best attempt (~{best_word_count} words)")
                    digest = best_digest
                    word_count = best_word_count
                    top_count = len(digest.get("top_stories") or [])
                    overnight_count = len(digest.get("overnight_items") or [])
                else:
                    print(f"  ⚠  All {MAX_ATTEMPTS} attempts below minimums (~{word_count} words) — proceeding with best result")
            else:
                print(f"  ✅  Digest generated: ~{word_count} words, {top_count} top stories, "
                      f"{overnight_count} overnight items")
                # Recorded so run.py can report what cleanup removes afterwards.
                digest["_words_at_generation"] = word_count
            return digest

        except (anthropic.APIError,) + _RETRYABLE_API_ERRORS as e:
            if attempt < MAX_ATTEMPTS - 1:
                wait = 5 * (attempt + 1)
                print(f"  ⚠  API error (retrying in {wait}s): {e}")
                time.sleep(wait)
            else:
                print(f"  ✗  API error (giving up): {e}")
                # An earlier attempt may already have produced a usable, if
                # thin, digest; an expansion retry that then hits an API error
                # used to throw it away and cost the day's brief. Validation
                # still decides whether it is fit to send.
                if best_digest:
                    print(f"::warning title=Digest from an earlier attempt::the final "
                          f"API call failed ({type(e).__name__}); using the best earlier "
                          f"draft (~{best_word_count} words)")
                    return best_digest
                raise
        except json.JSONDecodeError as e:
            if attempt < MAX_ATTEMPTS - 1:
                print(f"  ⚠  JSON parse error (retrying): {e}")
                time.sleep(2)
            else:
                print(f"  ✗  JSON parse error: {e}")
                if best_digest:
                    print(f"::warning title=Digest from an earlier attempt::the final "
                          f"response was not valid JSON; using the best earlier draft "
                          f"(~{best_word_count} words)")
                    return best_digest
                raise

    # All attempts exhausted via exceptions — return best if available
    if best_digest:
        return best_digest
    raise RuntimeError("Failed to generate digest after all attempts")


ANALYSIS_MINIMUM = 3


def fill_analysis(payload: dict, digest: dict, minimum: int = ANALYSIS_MINIMUM) -> list[str]:
    """Bring a short Analysis section up to `minimum` pieces from the input.

    On 22 October the section ran two pieces while eight notable reports went
    unused, CSIS Korea Chair work among them. The main call is told the
    minimum, but it is choosing among a hundred things; this asks a second,
    small question with only the unused pieces in front of it. Every entry
    added is one of those pieces, by its exact URL, written from its own
    title and summary. Returns log lines; never raises.
    """
    try:
        import coverage_audit
        have = list(digest.get("opeds_today") or [])
        n = len(have) + len(digest.get("academic_today") or [])
        if n >= minimum or len(have) >= 4:
            return []
        used_src = {str(o.get("source", "")).strip().lower() for o in have}
        by_url = {str(a.get("url", "")).strip(): a
                  for t in ("tier2", "tier3") for a in payload.get(t) or [] if isinstance(a, dict)}
        cands = []
        for u in coverage_audit.unused_analysis(payload, digest, limit=12):
            a = by_url.get(str(u.get("url", "")).strip())
            if not a or str(u.get("source", "")).strip().lower() in used_src or a.get("kind") == "event":
                continue
            cands.append(a)
        # CSIS's own work first: the brief goes out under the Korea Chair's name.
        cands.sort(key=lambda a: "csis" not in f'{a.get("feed", "")} {a.get("source", "")} {a.get("url", "")}'.lower())
        cands = cands[:6]
        if not cands:
            return []
        want = min(minimum - n, 4 - len(have), len(cands))
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            return []
        client = anthropic.Anthropic(api_key=api_key)
        listing = json.dumps([{"url": a.get("url"), "source": a.get("source"), "title": a.get("title"),
                               "summary": str(a.get("summary", ""))[:800], "kind": a.get("kind"),
                               "authors": a.get("authors")} for a in cands],
                             ensure_ascii=False, indent=1)
        prompt = f"""The Analysis section of today's brief has {n} piece(s); it needs {minimum}.
These tier-2/3 pieces are in today's input and were not used:
{listing}

Choose up to {want} that are recent, substantive and primarily about Korea or needed by a Korea policy analyst today. Skip anything that reads as an old back-catalog essay, a news report, or that repeats a piece already in the section: {json.dumps([o.get("headline") for o in have], ensure_ascii=False)}.
Return JSON only: {{"opeds_today": [...]}}. Each entry: url (copied exactly from the list), source, headline (the exact title, translated to English if it is Korean), authors (from the list, or null), central_argument (one sentence, the thesis itself), summary (one sentence, from the summary given; add nothing the summary does not say). An empty array is correct if none qualifies."""
        out = _stream_claude(client, [{"role": "user", "content": prompt}], max_tokens=2000,
                             model=FAST_MODEL)
        allowed = {str(a.get("url", "")).strip() for a in cands}
        added = [o for o in (out.get("opeds_today") or [])
                 if isinstance(o, dict) and str(o.get("url", "")).strip() in allowed
                 and o.get("headline") and o.get("summary")][:want]
        if added:
            digest["opeds_today"] = have + added
        return [f"Analysis filled: +{len(added)} ({'; '.join(str(o.get('source')) for o in added)})"
                if added else "Analysis fill: no unused piece qualified"]
    except Exception as e:                                      # noqa: BLE001
        return [f"Analysis fill skipped: {e}"]


def regenerate_digest(payload: dict, previous_digest: dict,
                      validation_warnings: list[str], db_context: str = "",
                      attempt: int = 0, recent_coverage: str = "",
                      cleanup_log: list[str] | None = None) -> dict:
    """Re-generate digest by sending validation feedback to Claude.

    Reuses the same collected articles — only re-calls the Claude API with
    the previous output and specific instructions to fix validation failures.
    First retry uses Sonnet (cost-efficient); subsequent retries escalate to Opus.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY environment variable.")
    client = anthropic.Anthropic(api_key=api_key)
    from zoneinfo import ZoneInfo
    date_str = datetime.now(ZoneInfo("America/New_York")).strftime("%A, %B %-d, %Y")
    user_prompt = build_user_prompt(payload, date_str, db_context=db_context,
                                    recent_coverage=recent_coverage)

    word_count = _count_digest_words(previous_digest)
    warning_list = "\n".join(f"  - {w}" for w in validation_warnings)

    # What the cleanup pass actually deleted, verbatim. Without it the model
    # sees only the shortfall, not its cause: it is handed back an already
    # cleaned digest, so the items it wrote and lost are simply absent, and
    # nothing distinguishes "you wrote too little" from "you wrote plenty and
    # a quarter of it was removed for repeating articles across sections".
    # Told the first, the model adds more of what is being deleted.
    removals = [ln.strip() for ln in (cleanup_log or [])
                if "Removed" in ln or "Dropped" in ln]
    removal_block = ""
    if removals:
        shown = removals[:25]
        removal_block = (
            f"\n\nBEFORE it was measured, your previous draft lost {len(removals)} "
            "item(s) to the automatic cleanup pass. This is why the word count is "
            "short — not because you wrote too little. Here is exactly what was "
            "removed and why:\n"
            + "\n".join(f"  - {r}" for r in shown)
            + (f"\n  ...and {len(removals) - len(shown)} more"
               if len(removals) > len(shown) else "")
            + "\n\nEvery article may appear in ONE section only. Re-using a URL in a "
              "second section does not lengthen the brief — the second copy is "
              "deleted and the words are lost. To reach the minimum, bring in "
              "DIFFERENT articles from the ones supplied, not the same articles "
              "again in more places."
        )

    fix_prompt = (
        f"Your previous digest failed validation with these issues:\n"
        f"{warning_list}\n\n"
        f"Current word count after cleanup: ~{word_count} words."
        f"{removal_block}\n\n"
        "Return a COMPLETE corrected digest JSON that fixes ALL issues above. "
        "Keep everything that was correct — only fix what failed. Specifically:\n"
        "- If word count is too low: write more substantive body text for each story "
        "(2-3 sentences per top_stories, 2-3 per overnight_items) and add more items.\n"
        "- If top_stories count is too low: include at least 3 top stories from the articles.\n"
        "- If overnight_items count is too low: include at least 4 overnight_items (max 6) drawn from "
        "DIVERSE sources (Korea Herald, JoongAng, Reuters, AP, Nikkei, SCMP — NOT all Yonhap). "
        "A post-processing filter removes excess items from any single source, so if you "
        "put 6 Yonhap items the section will shrink to 2 and fail validation again.\n"
        "- If morning_memo is too short: include exactly 3 items.\n"
        "- If KCNA delta is missing: generate the kcna_delta section from Tier 4 data.\n"
        "- If RE: line is missing: write a crisp one-liner RE: summary.\n"
        "Return ONLY valid JSON.\n\n"
        "Here is your previous output:\n"
        + json.dumps(previous_digest, ensure_ascii=False)[:8000]
    )

    messages = [
        {"role": "user", "content": user_prompt + "\n\n---\n\n" + fix_prompt},
    ]

    # First retry uses Sonnet (cost-efficient); subsequent retries
    # escalate to Opus if Sonnet couldn't fix the issues.
    retry_model = FAST_MODEL if attempt == 0 else PRIMARY_MODEL
    model_label = "Sonnet" if attempt == 0 else "Opus"
    print(f"  Sending validation feedback to Claude via {model_label} ({len(validation_warnings)} issues)...")
    try:
        digest = _stream_claude(client, messages, model=retry_model)
        # Preserve market data
        if payload.get("market_indicators") and not digest.get("market_indicators"):
            digest["market_indicators"] = payload["market_indicators"]
        new_word_count = _count_digest_words(digest)
        top_count = len(digest.get("top_stories") or [])
        overnight_count = len(digest.get("overnight_items") or [])
        digest["_words_at_generation"] = new_word_count
        print(f"  ✅  Re-generated: ~{new_word_count} words, {top_count} top stories, "
              f"{overnight_count} overnight items")
        return digest
    except (anthropic.APIError, json.JSONDecodeError) + _RETRYABLE_API_ERRORS as e:
        print(f"  ⚠  Re-generation failed ({e}) — keeping previous digest")
        return previous_digest


if __name__ == "__main__":
    payload = json.loads(Path("collected.json").read_text())
    digest = generate_digest(payload)
    Path("digest.json").write_text(json.dumps(digest, ensure_ascii=False, indent=2))
    print("  → Written to digest.json")
