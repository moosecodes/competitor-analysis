/**
 * A FICTIONAL sample report, used by the tests and by `npm run dev:mock`.
 * Every company, figure and source here is invented (sources use the reserved
 * .example domain). It is never served in production.
 */
import type { CompanyProfile, Dimension, Report, ReportList } from "../api/types";

const scores = (values: number[], notes: string[]): CompanyProfile["scores"] =>
  (
    [
      "Market position",
      "Product portfolio",
      "Technology & innovation",
      "Pricing power",
      "Operations & supply chain",
      "Brand & customer sentiment",
    ] as Dimension[]
  ).map((dimension, i) => ({ dimension, score: values[i] ?? 5, rationale: notes[i] ?? "" }));

export const sampleReport: Report = {
  schema_version: 1,
  slug: "northwind-robotics",
  company: "Northwind Robotics",
  website: "northwindrobotics.example",
  sector: "Warehouse automation",
  generated_at: "2026-11-27T09:30:00Z",
  headline:
    "Northwind leads on autonomy software but is being out-priced in the mid-market as Contoso scales hardware-as-a-service.",
  executive_summary:
    "Northwind Robotics holds the strongest technology position among warehouse-automation vendors in this set, with its fleet-orchestration software cited as best in class and a 31% share of new large-site deployments. Its weakness is cost: Contoso's subscription model undercuts Northwind's upfront pricing by roughly a third for sites under 50,000 m², the segment growing fastest. Supply-chain exposure to a single actuator supplier and slower European expansion are the main risks. Northwind should package its software for mid-market sites, dual-source actuators, and use its reliability record in a sharper brand story.",
  sector_overview:
    "Warehouse automation is growing about 14% a year as e-commerce volumes and labour shortages push mid-sized operators to automate. Buyers are shifting from capital purchases to subscriptions, and software for coordinating mixed fleets is becoming the main point of differentiation.",
  key_findings: [
    { text: "Northwind won 31% of new deployments at sites over 100,000 m² in the last year, more than any rival.", source_ids: [1, 2] },
    { text: "Contoso's robots-as-a-service plans start about 35% below Northwind's equivalent upfront cost over three years.", source_ids: [3] },
    { text: "Analysts rate Northwind's fleet-orchestration software the most capable in the market, especially for mixed fleets.", source_ids: [2, 4] },
    { text: "A single supplier provides about 70% of Northwind's actuators, a concentration flagged in its own filings.", source_ids: [5] },
    { text: "Fabrikam is consolidating the European market through acquisitions while Northwind's EU revenue grew only 6%.", source_ids: [6, 7] },
  ],
  companies: [
    {
      name: "Northwind Robotics",
      is_target: true,
      tagline: "Premium autonomy for large, complex sites",
      description:
        "Builds autonomous mobile robots and the orchestration software that coordinates them. Sells mainly to large third-party logistics providers through upfront hardware sales plus software licences.",
      strengths: [
        { text: "Best-rated orchestration software for mixed fleets", source_ids: [2, 4] },
        { text: "Highest uptime in independent field trials (99.4%)", source_ids: [8] },
      ],
      weaknesses: [
        { text: "Upfront pricing is uncompetitive for mid-sized sites", source_ids: [3] },
        { text: "Heavy dependence on one actuator supplier", source_ids: [5] },
      ],
      scores: scores([8, 7, 9, 5, 6, 7], [
        "Leads large-site deployments but is weaker in the mid-market.",
        "Broad robot range; no subscription bundle yet.",
        "Orchestration software is consistently rated best in class.",
        "Premium pricing is being undercut by subscription rivals.",
        "Single-supplier actuator risk limits resilience.",
        "Strong reliability reputation among large operators.",
      ]),
    },
    {
      name: "Contoso Automation",
      is_target: false,
      tagline: "Robots as a service for the mid-market",
      description:
        "Offers subscription robot fleets with no upfront cost, aimed at operators with 10,000-50,000 m² sites. Growing quickly with an aggressive channel-partner programme.",
      strengths: [{ text: "Lowest entry cost through subscription pricing", source_ids: [3] }],
      weaknesses: [{ text: "Software struggles with mixed-vendor fleets", source_ids: [4] }],
      scores: scores([7, 6, 6, 9, 7, 6], [
        "Fastest-growing vendor in mid-sized sites.",
        "Narrower range focused on picking and transport.",
        "Capable but less advanced orchestration.",
        "Subscription model sets the price benchmark.",
        "Diversified suppliers after 2025 restructuring.",
        "Well liked by smaller operators; less known in enterprise.",
      ]),
    },
    {
      name: "Fabrikam Systems",
      is_target: false,
      tagline: "Integrated automation, consolidating Europe",
      description:
        "A conveyor and sortation incumbent expanding into mobile robots through acquisitions, with a strong installed base in Europe.",
      strengths: [{ text: "Large European installed base and service network", source_ids: [6] }],
      weaknesses: [{ text: "Acquired product lines are not yet integrated", source_ids: [7] }],
      scores: scores([7, 8, 5, 6, 8, 6], [
        "Strong in Europe, modest in North America.",
        "Broadest portfolio after recent acquisitions.",
        "Robotics software lags its hardware.",
        "Bundled pricing protects margins in existing accounts.",
        "Mature manufacturing and service operations.",
        "Trusted incumbent, but seen as slow.",
      ]),
    },
    {
      name: "Tailspin Dynamics",
      is_target: false,
      tagline: "Low-cost robots for high-volume picking",
      description: "A newer entrant selling simple, inexpensive picking robots, mostly to e-commerce fulfilment centres.",
      strengths: [{ text: "Very low unit cost", source_ids: [9] }],
      weaknesses: [{ text: "Limited support outside North America", source_ids: [9] }],
      scores: scores([4, 4, 6, 8, 5, 5], [
        "Small share, growing from a low base.",
        "Focused on a single use case.",
        "Promising vision-guided picking.",
        "Undercuts everyone on hardware price.",
        "Thin service network.",
        "Little brand recognition yet.",
      ]),
    },
  ],
  products: [
    { name: "Fleet Orchestrator", description: "Software that runs mixed fleets of warehouse robots.", sales: "$412M revenue in FY2025, up 31%", source_ids: [1] },
    { name: "Autonomous forklifts", description: "Driverless forklifts for distribution centres.", sales: "$610M revenue in FY2025", source_ids: [2] },
    { name: "Picking arms", description: "Robot arms for e-commerce order picking.", sales: "Not disclosed", source_ids: [1] },
  ],
  swot: {
    strengths: [
      { text: "Market-leading fleet-orchestration software", source_ids: [2] },
      { text: "Proven reliability at the largest sites", source_ids: [8] },
    ],
    weaknesses: [
      { text: "No subscription offer for mid-sized operators", source_ids: [3] },
      { text: "Slow growth in Europe", source_ids: [7] },
    ],
    opportunities: [
      { text: "Mid-market operators are automating fastest", source_ids: [1] },
      { text: "Licensing orchestration software to mixed fleets", source_ids: [4] },
    ],
    threats: [
      { text: "Subscription pricing resets buyer expectations", source_ids: [3] },
      { text: "Actuator supply disruption", source_ids: [5] },
    ],
  },
  risks: [
    {
      title: "Actuator supply concentration",
      description: "A disruption at its main actuator supplier would halt most new robot shipments for months.",
      severity: "high",
      source_ids: [5],
    },
    {
      title: "Mid-market price erosion",
      description: "Subscription rivals are winning the fastest-growing segment on cost, pulling down average deal sizes.",
      severity: "medium",
      source_ids: [3],
    },
    {
      title: "European consolidation",
      description: "Fabrikam's acquisitions could lock up European integrator channels.",
      severity: "low",
      source_ids: [6],
    },
  ],
  recommendations: [
    {
      title: "Launch a subscription tier for sites under 50,000 m²",
      rationale: "Matches Contoso's entry price while keeping Northwind's software advantage as the differentiator.",
      priority: "high",
      horizon: "0-6 months",
      source_ids: [3],
    },
    {
      title: "Qualify a second actuator supplier",
      rationale: "Cuts the single largest operational risk named in Northwind's own filings.",
      priority: "high",
      horizon: "0-6 months",
      source_ids: [5],
    },
    {
      title: "License orchestration software for third-party robots",
      rationale: "Turns the strongest asset into revenue from sites running mixed fleets.",
      priority: "medium",
      horizon: "6-18 months",
      source_ids: [4],
    },
    {
      title: "Partner with a European integrator",
      rationale: "Faster than organic expansion while Fabrikam consolidates the channel.",
      priority: "medium",
      horizon: "18+ months",
      source_ids: [6, 7],
    },
  ],
  conclusion:
    "Northwind's technology lead is real but won't hold the mid-market on its own. A subscription offer and a second supplier address the two most urgent gaps.",
  sources: [
    { id: 1, title: "Warehouse automation deployments, 2026 market review", url: "https://research.example/warehouse-2026", domain: "research.example" },
    { id: 2, title: "Northwind wins share at mega-sites", url: "https://logistics-news.example/northwind-share", domain: "logistics-news.example" },
    { id: 3, title: "Robots as a service: total cost compared", url: "https://ops-weekly.example/raas-cost", domain: "ops-weekly.example" },
    { id: 4, title: "Fleet orchestration software benchmark", url: "https://analyst.example/orchestration-benchmark", domain: "analyst.example" },
    { id: 5, title: "Northwind Robotics annual report: risk factors", url: "https://northwind.example/annual-report", domain: "northwind.example" },
    { id: 6, title: "Fabrikam closes third European acquisition", url: "https://eu-industry.example/fabrikam", domain: "eu-industry.example" },
    { id: 7, title: "Regional revenue breakdown for automation vendors", url: "https://research.example/regional", domain: "research.example" },
    { id: 8, title: "Independent AMR uptime field trial", url: "https://lab.example/amr-uptime", domain: "lab.example" },
    { id: 9, title: "Tailspin Dynamics bets on cheap picking robots", url: "https://startup-wire.example/tailspin", domain: "startup-wire.example" },
  ],
  stats: {
    model: "gpt-6-luna",
    research_rounds: 2,
    queries: [
      "Northwind Robotics market share warehouse automation 2026",
      "Northwind Robotics vs Contoso Automation pricing",
      "warehouse robot fleet orchestration software comparison",
      "Northwind Robotics supply chain actuator supplier",
      "Fabrikam Systems Europe acquisitions robotics",
    ],
    duration_seconds: 58.4,
    verification: { checked: 41, supported: 38, corrected: 2, removed: 1, unchecked: 0 },
    input_tokens: 48210,
    output_tokens: 3920,
  },
};

export const sampleList: ReportList = {
  featured: [
    {
      slug: sampleReport.slug,
      company: sampleReport.company,
      website: sampleReport.website,
      sector: sampleReport.sector,
      headline: sampleReport.headline,
      competitors: ["Contoso Automation", "Fabrikam Systems", "Tailspin Dynamics"],
      model: sampleReport.stats.model,
      generated_at: sampleReport.generated_at,
      featured: true,
      expires_at: null,
    },
  ],
  recent: [
    {
      slug: "contoso-automation",
      company: "Contoso Automation",
      sector: "Warehouse automation",
      headline: "Contoso is winning the mid-market on subscription pricing but trails on software.",
      competitors: ["Northwind Robotics", "Fabrikam Systems"],
      model: "gpt-4o-mini",
      generated_at: "2026-11-26T15:00:00Z",
      featured: false,
      expires_at: "2026-12-03T15:00:00Z",
    },
  ],
};
