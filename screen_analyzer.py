import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from android_control import capture_screen

BASE_DIR = Path(__file__).parent
OUTPUT_DIR = BASE_DIR / "output" / "analysis"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

CATEGORIES = {
    "AI & Machine Learning": [
        "artificial intelligence", "machine intelligence",
        "machine learning", "deep learning", "reinforcement learning",
        "supervised learning", "unsupervised learning",
        "self-supervised learning", "federated learning",
        "transfer learning", "neural network", "neural networks",
        "transformer model", "transformer architecture",
        "large language model", "large language models",
        "llm", "llms", "multimodal model", "multimodal AI",
        "generative ai", "generative model", "foundation model",
        "foundation models", "reasoning model", "reasoning models",
        "agentic ai", "AI agent", "AI agents", "autonomous agent",
        "autonomous agents", "AI assistant", "AI assistants",
        "chatgpt", "openai", "gpt", "gpt-4", "gpt-5",
        "gemini", "google deepmind", "claude", "anthropic",
        "copilot", "perplexity AI", "mistral AI", "llama",
        "deepseek", "qwen", "grok", "meta AI",
        "computer vision", "natural language processing",
        "natural language understanding", "speech recognition",
        "speech synthesis", "text to speech", "image generation",
        "video generation", "AI coding", "code generation",
        "prompt engineering", "retrieval augmented generation",
        "rag", "vector database", "embedding model",
        "fine tuning", "model training", "inference",
        "ollama", "vllm", "sglang", "llama.cpp", "llama-cpp",
        "tensorrt-llm", "triton inference server",
        "text generation inference", "tgi",
        "llm serving", "continuous batching", "paged attention",
        "kv cache",
        "AI benchmark", "AI safety", "AI alignment",
        "hallucination", "synthetic data", "robotics",
        "humanoid robot", "autonomous robotics", "edge AI",
        "on-device AI", "AI chip", "AI accelerator"
    ],
    "Technology News": [
        "technology", "tech news", "technology news",
        "tech industry", "tech company", "tech companies",
        "technology company", "technology companies",
        "innovation", "digital transformation",
        "emerging technology", "next generation technology",
        "product launch", "product announcement",
        "product release", "new product", "hardware launch",
        "software launch", "technology update",
        "tech startup", "startup funding", "venture capital",
        "semiconductor", "semiconductors", "microchip",
        "microprocessor", "processor", "CPU", "GPU", "NPU",
        "chipset", "chip manufacturing", "chip fabrication",
        "advanced packaging", "foundry", "lithography",
        "data center", "data centers", "cloud computing",
        "edge computing", "distributed computing",
        "high performance computing", "quantum computing",
        "internet of things", "IoT", "5G", "6G",
        "fiber optic", "satellite internet", "broadband",
        "telecommunications", "network infrastructure",
        "hyperscaler", "cloud infrastructure",
        "open source", "enterprise software",
        "technology regulation", "digital privacy",
        "tech acquisition", "merger", "acquisition",
        "research lab", "technology partnership",
        "patent", "patent filing", "technical breakthrough",
        "cyber physical systems", "digital infrastructure"
    ],
    "Consumer Technology": [
        "consumer technology", "consumer electronics",
        "smartphone", "smartphones", "mobile phone",
        "mobile phones", "iphone", "ipad", "ios",
        "android", "samsung galaxy", "google pixel",
        "pixel phone", "oneplus", "xiaomi", "redmi",
        "realme", "oppo", "vivo", "huawei",
        "honor", "motorola", "nothing phone",
        "macbook", "mac mini", "imac", "apple watch",
        "smartwatch", "wearable", "wearables",
        "wireless earbuds", "headphones", "bluetooth",
        "laptop", "laptops", "notebook computer",
        "desktop computer", "windows", "macos",
        "chromeos", "tablet", "tablets",
        "smart television", "smart tv", "OLED",
        "AMOLED", "display technology", "foldable phone",
        "foldable display", "battery technology",
        "fast charging", "wireless charging",
        "camera sensor", "computational photography",
        "mirrorless camera", "digital camera",
        "gaming console", "playstation", "xbox",
        "nintendo switch", "handheld gaming",
        "virtual reality", "augmented reality",
        "mixed reality", "spatial computing",
        "smart home", "home automation",
        "robot vacuum", "electric vehicle",
        "EV", "electric car", "autonomous driving",
        "driver assistance", "infotainment system",
        "consumer device", "device review",
        "firmware update", "operating system update"
    ],
    "Software Engineering": [
        "software engineering", "software development",
        "software developer", "software developers",
        "programming", "programming language",
        "developer tools", "developer platform",
        "software architecture", "system architecture",
        "backend development", "frontend development",
        "full stack development", "web development",
        "mobile development", "application development",
        "API", "APIs", "REST API", "GraphQL",
        "microservices", "monolithic architecture",
        "distributed systems", "event driven architecture",
        "database", "databases", "SQL", "PostgreSQL",
        "MySQL", "SQLite", "MongoDB", "Redis",
        "vector database", "data engineering",
        "data pipeline", "ETL", "Apache Kafka",
        "Apache Spark", "Docker", "Kubernetes",
        "containerization", "virtualization",
        "CI/CD", "continuous integration",
        "continuous deployment", "DevOps", "DevSecOps",
        "site reliability engineering", "SRE",
        "observability", "monitoring", "logging",
        "debugging", "profiling", "code review",
        "unit testing", "integration testing",
        "automated testing", "test automation",
        "Git", "GitHub", "GitLab", "Bitbucket",
        "open source project", "open source software",
        "Linux", "kernel", "terminal", "command line",
        "shell scripting", "bash", "zsh", "PowerShell",
        "Python", "JavaScript", "TypeScript", "Java",
        "C++", "C#", "Rust", "Go", "Golang",
        "Ruby", "PHP", "Swift", "Kotlin", "Dart",
        "React", "Next.js", "Vue", "Angular",
        "Node.js", "Django", "Flask", "FastAPI",
        "Spring Boot", "TensorFlow", "PyTorch",
        "compiler", "programming framework",
        "package manager", "dependency management",
        "software release", "version control",
        "code optimization", "memory management",
        "concurrency", "parallel computing",
        "WebAssembly", "serverless", "edge functions",
        "authentication", "authorization",
        "software vulnerability", "patch release",
        "developer experience", "technical documentation"
    ],
    "Cybersecurity": [
        "cybersecurity", "cyber security",
        "information security", "computer security",
        "network security", "application security",
        "cloud security", "endpoint security",
        "mobile security", "operational security",
        "security vulnerability", "vulnerability",
        "critical vulnerability", "zero day", "zero-day",
        "CVE", "exploit", "exploitation", "proof of concept",
        "remote code execution", "RCE",
        "privilege escalation", "arbitrary code execution",
        "SQL injection", "cross site scripting", "XSS",
        "cross site request forgery", "CSRF",
        "command injection", "buffer overflow",
        "memory corruption", "authentication bypass",
        "sandbox escape", "supply chain attack",
        "software supply chain", "dependency confusion",
        "malware", "ransomware", "spyware", "adware",
        "trojan", "rootkit", "bootkit", "worm",
        "botnet", "keylogger", "infostealer",
        "credential theft", "password theft",
        "phishing", "spear phishing", "smishing",
        "social engineering", "business email compromise",
        "data breach", "data leak", "information leak",
        "credential leak", "account takeover",
        "identity theft", "insider threat",
        "denial of service", "distributed denial of service",
        "DDoS", "traffic hijacking", "DNS hijacking",
        "man in the middle", "MITM",
        "packet sniffing", "network intrusion",
        "intrusion detection", "intrusion prevention",
        "firewall", "endpoint detection", "EDR",
        "SIEM", "SOC", "threat intelligence",
        "incident response", "digital forensics",
        "penetration testing", "red team", "blue team",
        "security audit", "security assessment",
        "patch management", "security patch",
        "encryption", "end to end encryption",
        "cryptography", "public key infrastructure",
        "TLS", "SSL", "certificate authority",
        "multi factor authentication", "MFA",
        "passkey", "password manager", "zero trust",
        "privacy", "digital privacy", "browser privacy",
        "file shredding", "secure file deletion",
        "securely overwrites", "artifact purge",
        "shell history", "kernel memory",
        "temporary workspace", "security researcher"
    ],
    "World News": [
        "world news", "international news", "breaking news",
        "global news", "current events", "latest news",
        "international relations", "foreign policy",
        "diplomacy", "diplomatic relations",
        "summit", "bilateral talks", "peace talks",
        "ceasefire", "peace agreement", "treaty",
        "United Nations", "UN Security Council",
        "NATO", "European Union", "EU",
        "geopolitics", "geopolitical tensions",
        "international conflict", "armed conflict",
        "military operation", "military exercise",
        "war", "invasion", "airstrike", "missile strike",
        "border dispute", "territorial dispute",
        "humanitarian crisis", "refugee crisis",
        "displacement", "human rights",
        "election", "general election", "presidential election",
        "parliament", "legislation", "bill passed",
        "government", "cabinet", "prime minister",
        "president", "minister", "political party",
        "constitutional court", "supreme court",
        "court ruling", "public policy",
        "protest", "demonstration", "civil unrest",
        "political reform", "corruption investigation",
        "economic policy", "central bank",
        "interest rate", "inflation", "recession",
        "GDP", "economic growth", "unemployment",
        "trade agreement", "trade war", "tariffs",
        "sanctions", "export controls", "global markets",
        "stock market", "oil prices", "energy crisis",
        "food security", "supply chain disruption",
        "climate policy", "natural disaster",
        "earthquake", "flood", "cyclone", "hurricane",
        "wildfire", "drought", "extreme weather",
        "public health emergency", "disease outbreak",
        "epidemic", "pandemic", "WHO",
        "space mission", "international cooperation",
        "Bangladesh", "South Asia", "Asia Pacific",
        "Middle East", "Europe", "Africa",
        "North America", "Latin America"
    ],
    "Science & Discoveries": [
        "scientific discovery", "research breakthrough",
        "scientific research", "peer reviewed study",
        "research paper", "academic paper",
        "preprint", "clinical trial", "laboratory study",
        "experimental results", "new findings",
        "physics", "quantum physics", "particle physics",
        "quantum computing", "quantum processor",
        "biology", "molecular biology", "genetics",
        "genomics", "biotechnology", "bioinformatics",
        "CRISPR", "gene editing", "DNA sequencing",
        "RNA", "protein structure", "cell biology",
        "microbiology", "neuroscience", "brain research",
        "medicine", "medical research", "drug discovery",
        "vaccine research", "clinical research",
        "astronomy", "astrophysics", "cosmology",
        "NASA", "ESA", "space exploration",
        "space telescope", "James Webb Space Telescope",
        "Hubble Space Telescope", "exoplanet",
        "black hole", "gravitational waves",
        "dark matter", "dark energy", "supernova",
        "planetary science", "lunar mission",
        "Mars mission", "space probe", "spacecraft",
        "rocket launch", "satellite launch",
        "earth science", "geology", "oceanography",
        "climate science", "environmental science",
        "paleontology", "archaeology",
        "materials science", "nanotechnology",
        "renewable energy", "solar energy",
        "fusion energy", "nuclear fusion",
        "battery chemistry", "carbon capture",
        "scientific instrument", "telescope",
        "microscope", "new species", "fossil discovery",
        "discovery", "experiment"
    ]
}


# Additional niche vocabulary: additive extension of the base categories.
EXTRA_VOCABULARY = {
    "AI & Machine Learning": [
        "mixture of experts", "MoE", "test time compute",
        "chain of thought", "reasoning trace", "inference scaling",
        "context window", "long context", "tokenization",
        "token throughput", "quantization", "model distillation",
        "speculative decoding", "model routing", "tool calling",
        "function calling", "computer use agent", "browser agent",
        "multi agent system", "multi-agent system",
        "agent orchestration", "agent framework",
        "AI workflow", "AI automation", "AI orchestration",
        "world model", "vision language model",
        "vision-language model", "vision language action",
        "speech to text", "audio model", "voice model",
        "diffusion model", "latent diffusion",
        "stable diffusion", "image diffusion",
        "video diffusion", "3D generation", "3D model generation",
        "synthetic media", "AI avatar", "AI video editor",
        "AI search", "AI research assistant", "AI coding assistant",
        "code interpreter", "model context protocol", "MCP server",
        "AI evaluation", "model evaluation", "red teaming",
        "guardrails", "AI governance", "responsible AI",
        "machine unlearning", "continual learning",
        "active learning", "knowledge distillation",
        "parameter efficient fine tuning", "LoRA",
        "QLoRA", "GPU inference", "inference engine",
        "model serving", "model deployment", "AI infrastructure",
        "AI accelerator", "neural processing unit",
        "NPU", "training data", "dataset curation",
        "data labeling", "multimodal reasoning",
        "retrieval system", "semantic search",
        "vector embeddings", "embedding model",
        "AI benchmark", "model leaderboard",
        "neuralink", "brain-computer interface", "brain computer interface",
        "blindsight",
        "video model", "video models",
    ],
    "Technology News": [
        "advanced semiconductor", "semiconductor industry",
        "semiconductor manufacturing", "wafer fabrication",
        "chiplet", "chiplets", "3 nanometer", "2 nanometer",
        "process node", "EUV lithography", "high bandwidth memory",
        "HBM", "DRAM", "NAND flash", "memory chip",
        "silicon photonics", "photonic computing",
        "neuromorphic computing", "optical computing",
        "RISC-V", "ARM architecture", "x86 architecture",
        "data center GPU", "AI data center", "GPU cluster",
        "liquid cooling", "data center power",
        "cloud native", "hybrid cloud", "multi cloud",
        "private cloud", "public cloud", "cloud migration",
        "server infrastructure", "bare metal server",
        "high speed networking", "Wi-Fi 7", "Wi-Fi 6E",
        "Bluetooth LE", "satellite connectivity",
        "direct to cell", "low earth orbit",
        "LEO satellite", "undersea cable",
        "submarine cable", "internet infrastructure",
        "network outage", "service outage",
        "technology acquisition", "tech merger",
        "antitrust investigation", "digital competition",
        "platform regulation", "app store policy",
        "technology export restriction", "export restriction",
        "hardware security", "open hardware",
        "industrial automation", "digital twin",
        "edge device", "smart manufacturing",
        "technology roadmap", "product roadmap",
        "technology demonstration", "prototype unveiled",
        "commercial deployment", "technology partnership"
    ],
    "Consumer Technology": [
        "phone camera", "periscope camera", "telephoto lens",
        "ultrawide camera", "image sensor", "camera stabilization",
        "optical image stabilization", "OIS",
        "electronic image stabilization", "EIS",
        "screen refresh rate", "120Hz display",
        "LTPO display", "high refresh rate",
        "under display camera", "in display fingerprint",
        "fingerprint sensor", "face recognition",
        "silicon carbon battery", "battery health",
        "battery degradation", "charging speed",
        "reverse wireless charging", "USB-C",
        "USB 4", "Thunderbolt", "Wi-Fi calling",
        "eSIM", "dual SIM", "satellite messaging",
        "phone durability", "water resistance",
        "IP68 rating", "repairability", "right to repair",
        "software support", "Android update",
        "iOS update", "security update",
        "desktop operating system", "gaming laptop",
        "OLED monitor", "mini LED", "microLED",
        "4K monitor", "8K television", "HDR10",
        "Dolby Vision", "spatial audio",
        "noise cancellation", "active noise cancellation",
        "ANC", "smart glasses", "AR glasses",
        "VR headset", "mixed reality headset",
        "fitness tracker", "health wearable",
        "smart ring", "smart speaker", "voice assistant",
        "mesh Wi-Fi", "Wi-Fi router", "home security camera",
        "robotic lawn mower", "robot vacuum cleaner",
        "portable gaming PC", "gaming handheld",
        "cloud gaming", "game streaming",
        "electric scooter", "EV charging",
        "charging station", "vehicle software update"
    ],
    "Software Engineering": [
        "monorepo", "polyrepo", "repository",
        "pull request", "merge request", "commit",
        "branch protection", "code repository",
        "dependency vulnerability", "software dependency",
        "package registry", "npm package", "PyPI",
        "crates.io", "Maven Central", "NuGet",
        "software bill of materials", "SBOM",
        "static analysis", "dynamic analysis",
        "static application security testing", "SAST",
        "dynamic application security testing", "DAST",
        "software composition analysis", "SCA",
        "fuzz testing", "fuzzing", "property based testing",
        "mutation testing", "end to end testing",
        "load testing", "stress testing",
        "performance regression", "memory leak",
        "garbage collection", "race condition",
        "deadlock", "thread safety", "async programming",
        "asynchronous programming", "message queue",
        "message broker", "Apache Pulsar",
        "RabbitMQ", "gRPC", "WebSocket",
        "webhook", "API gateway", "service mesh",
        "Istio", "Envoy proxy", "Terraform",
        "infrastructure as code", "Ansible",
        "GitHub Actions", "GitLab CI", "Jenkins",
        "Argo CD", "Helm chart", "Prometheus",
        "Grafana", "OpenTelemetry", "distributed tracing",
        "feature flag", "blue green deployment",
        "canary deployment", "rollback",
        "database migration", "schema migration",
        "query optimization", "index optimization",
        "data lake", "data warehouse", "lakehouse",
        "Apache Flink", "dbt", "Airflow",
        "Jupyter notebook", "notebook environment",
        "WebGPU", "WebRTC", "WebGL",
        "React Native", "Flutter", "Svelte",
        "Astro framework", "Bun runtime", "Deno runtime",
        "Zig programming language", "Elixir",
        "Scala", "Clojure", "Haskell",
        "functional programming", "object oriented programming",
        "domain driven design", "clean architecture",
        "hexagonal architecture", "design pattern",
        "technical debt", "legacy code", "code refactoring",
        "API documentation", "SDK", "software development kit"
    ],
    "Cybersecurity": [
        "advanced persistent threat", "APT",
        "initial access", "lateral movement",
        "command and control", "C2 server",
        "persistence mechanism", "defense evasion",
        "living off the land", "LOLBins",
        "fileless malware", "polymorphic malware",
        "malware analysis", "reverse engineering",
        "binary analysis", "memory forensics",
        "disk forensics", "incident investigation",
        "threat hunting", "attack surface",
        "attack surface management", "exposure management",
        "external attack surface", "security posture",
        "misconfiguration", "cloud misconfiguration",
        "exposed database", "exposed credentials",
        "secret scanning", "API security",
        "API abuse", "broken access control",
        "insecure deserialization", "path traversal",
        "directory traversal", "server side request forgery",
        "SSRF", "local file inclusion", "LFI",
        "remote file inclusion", "RFI",
        "authentication flaw", "authorization flaw",
        "session hijacking", "session fixation",
        "token theft", "OAuth vulnerability",
        "SAML vulnerability", "JWT vulnerability",
        "pass the hash", "kerberoasting",
        "Active Directory attack", "domain controller",
        "privileged access management", "PAM",
        "identity and access management", "IAM",
        "multifactor authentication bypass", "MFA bypass",
        "SIM swapping", "DNS poisoning",
        "BGP hijacking", "certificate misissuance",
        "TLS interception", "cryptographic weakness",
        "weak encryption", "key management",
        "post quantum cryptography", "quantum resistant encryption",
        "browser exploit", "kernel exploit",
        "firmware vulnerability", "bootloader vulnerability",
        "IoT vulnerability", "industrial control system security",
        "OT security", "ICS security", "SCADA security",
        "container escape", "Kubernetes security",
        "Docker security", "cloud workload protection",
        "endpoint protection", "managed detection and response",
        "MDR", "XDR", "threat actor",
        "threat campaign", "indicators of compromise",
        "IOC", "tactics techniques and procedures",
        "TTPs", "security disclosure", "responsible disclosure",
        "bug bounty", "security advisory", "CVSS score",
        "CWE", "CISA", "MITRE ATT&CK",
        "security operations center", "cyber espionage",
        "hacktivism", "cyber warfare", "data exfiltration",
        "backup compromise", "disaster recovery security"
    ],
    "World News": [
        "foreign minister", "foreign ministry",
        "defense ministry", "interior ministry",
        "parliamentary election", "snap election",
        "election commission", "electoral reform",
        "voter turnout", "coalition government",
        "opposition party", "constitutional amendment",
        "referendum", "judicial review",
        "public inquiry", "parliamentary vote",
        "diplomatic mission", "ambassador",
        "embassy", "consulate", "bilateral agreement",
        "multilateral agreement", "diplomatic recognition",
        "peacekeeping mission", "peacekeeping forces",
        "border security", "border crossing",
        "territorial waters", "maritime dispute",
        "naval blockade", "military aid",
        "arms embargo", "defense agreement",
        "security alliance", "military alliance",
        "disarmament", "nuclear proliferation",
        "nuclear deterrence", "missile defense",
        "air defense system", "drone strike",
        "military escalation", "de escalation",
        "humanitarian aid", "aid corridor",
        "food assistance", "refugee settlement",
        "asylum policy", "migration policy",
        "forced displacement", "war crimes investigation",
        "international criminal court", "ICC",
        "international court of justice", "ICJ",
        "world trade organization", "WTO",
        "international monetary fund", "IMF",
        "world bank", "G7", "G20", "BRICS",
        "ASEAN", "African Union", "AU",
        "Arab League", "OPEC", "OPEC+",
        "sovereign debt", "debt restructuring",
        "currency crisis", "exchange rate",
        "foreign reserves", "trade deficit",
        "trade surplus", "commodity prices",
        "energy prices", "natural gas supply",
        "oil production", "shipping disruption",
        "maritime trade", "port closure",
        "global shipping", "food prices",
        "cost of living", "labor market",
        "public debt", "fiscal policy",
        "monetary policy", "interest rate decision",
        "climate summit", "COP climate conference",
        "carbon emissions", "climate adaptation",
        "disaster response", "emergency declaration",
        "public health authority", "disease surveillance",
        "border restrictions", "travel advisory"
    ],
    "Science & Discoveries": [
        "quantum entanglement", "quantum computer",
        "quantum processor", "quantum error correction",
        "quantum supremacy", "quantum advantage",
        "quantum sensor", "quantum network",
        "particle accelerator", "Large Hadron Collider",
        "Higgs boson", "neutrino", "antimatter",
        "subatomic particle", "fusion reactor",
        "tokamak", "stellarator", "plasma physics",
        "nuclear reactor", "small modular reactor",
        "SMR", "nuclear fission", "fusion plasma",
        "exoplanet atmosphere", "habitable planet",
        "solar system", "asteroid", "comet",
        "lunar lander", "lunar rover", "moon sample",
        "Mars rover", "interplanetary mission",
        "rocket propulsion", "reusable rocket",
        "space station", "orbital telescope",
        "radio astronomy", "gravitational lensing",
        "cosmic microwave background", "early universe",
        "stellar evolution", "planet formation",
        "tectonic plate", "volcanic eruption",
        "seismic activity", "ocean current",
        "coral reef", "marine biodiversity",
        "biodiversity loss", "ecosystem restoration",
        "species conservation", "evolutionary biology",
        "ancient DNA", "ancient genome",
        "human evolution", "fossil record",
        "stem cell", "stem cell therapy",
        "gene therapy", "mRNA technology",
        "protein folding", "AlphaFold",
        "single cell sequencing", "genome editing",
        "microbiome", "immunotherapy",
        "antibiotic resistance", "drug resistance",
        "pathogen", "infectious disease",
        "neurodegenerative disease", "brain imaging",
        "clinical evidence", "randomized controlled trial",
        "systematic review", "meta analysis",
        "observational study", "longitudinal study",
        "reproducibility", "replication study",
        "peer review", "scientific methodology",
        "materials discovery", "superconductor",
        "room temperature superconductor",
        "metamaterial", "graphene", "carbon nanotube",
        "perovskite solar cell", "solid state battery",
        "energy storage", "green hydrogen",
        "hydrogen fuel cell", "carbon sequestration",
        "climate model", "sea level rise",
        "glacier melt", "biodiversity monitoring",
        "environmental monitoring", "remote sensing"
    ]
}

for category, terms in EXTRA_VOCABULARY.items():
    if category not in CATEGORIES:
        raise RuntimeError(f"Unknown category: {category}")
    existing = {term.lower() for term in CATEGORIES[category]}
    CATEGORIES[category].extend(
        term for term in terms if term.lower() not in existing
    )


AD_TERMS = [
    "sponsored", "promoted", "advertisement",
    "use code", "promo code", "sign up now",
    "buy now", "limited offer"
]


def extract_text(image_path):
    result = subprocess.run(
        ["tesseract", str(image_path), "stdout", "-l", "eng"],
        capture_output=True,
        text=True,
        timeout=60
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr or "OCR failed")

    return result.stdout.strip()



# --- Bounded OCR-confusion repair (matching only) --------------------
#
# Tesseract occasionally reads the two-letter sequence "AI" as "Al" on
# the X feed (demonstrated: "Found an agentic Al company"). Keyword
# matching is an exact word-boundary match against the lowercased text,
# so the misread never matches the "ai" terms. `ocr_match_repair`
# returns a repaired copy of the matching text; the original extracted
# post text is never modified.

AI_FLAVOR_TOKENS = {
    "agentic", "ai", "llm", "gpt", "gemini", "chatgpt",
    "openai", "claude", "anthropic", "mistral", "deepseek", "grok",
}

AI_NOUN_TOKENS = {
    "company", "model", "product", "tool", "platform", "framework",
    "agent", "system", "benchmark", "service", "assistant", "api",
}


def _match_repair_token(token):
    return token.strip(".,;:!?\"'()[]").lower()


def ocr_match_repair(text):
    """Return a repaired copy of normalized text used only for matching.

    A standalone "al" (or the "a1" road/AI confusion) becomes "ai" only
    when the next token is an AI-noun AND an AI-flavored token appears
    within the two previous tokens. Names such as "Albert", roads like
    "A1", and other ordinary words are never rewritten.
    """
    tokens = text.split(" ")
    repaired = []

    for index, token in enumerate(tokens):
        low = _match_repair_token(token)
        if low in ("al", "a1"):
            next_token = ""
            for later in tokens[index + 1:]:
                candidate = _match_repair_token(later)
                if candidate:
                    next_token = candidate
                    break
            previous = [
                _match_repair_token(item)
                for item in tokens[max(0, index - 2):index]
            ]
            if next_token in AI_NOUN_TOKENS and any(
                word in AI_FLAVOR_TOKENS for word in previous
            ):
                repaired.append("ai")
                continue
        repaired.append(token)

    return " ".join(repaired)


def classify_text(text):
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    normalized = ocr_match_repair(normalized)

    def contains_term(term):
        pattern = r"(?<!\w)" + re.escape(term.lower()) + r"(?!\w)"
        return re.search(pattern, normalized) is not None

    categories = {}
    matched_terms = []

    for category, keywords in CATEGORIES.items():
        matches = [term for term in keywords if contains_term(term)]
        if matches:
            categories[category] = len(matches)
            matched_terms.extend(matches)

    # Generic words alone are weak evidence.
    weak_terms = {
        "technology", "global", "international", "innovation",
        "launch", "developer", "programming", "coding",
        "hacker", "apple", "google", "microsoft", "government",
        "economy", "research", "experiment", "chip"
    }

    strong_phrases = [
        "artificial intelligence breakthrough",
        "new artificial intelligence model",
        "new AI model released",
        "new reasoning model",
        "reasoning benchmark",
        "reasoning benchmarks",
        "state of the art performance",
        "model performance benchmark",
        "large language model",
        "multimodal AI model",
        "open source AI model",
        "AI model benchmark",
        "AI agent released",
        "AI teammates",
        "AI teammate",
        "AI-powered team collaboration",
        "AI assistant for teams",
        "AI agent for team collaboration",
        "machine learning breakthrough",
        "new chip architecture",
        "new processor announced",
        "semiconductor breakthrough",
        "product officially announced",
        "major product launch",
        "software release",
        "open source project released",
        "major software update",
        "critical security vulnerability",
        "actively exploited vulnerability",
        "zero day vulnerability",
        "remote code execution vulnerability",
        "data breach confirmed",
        "ransomware attack",
        "supply chain attack",
        "security patch released",
        "critical security flaw",
        "multi-pass file shredder",
        "shell history records",
        "volatile kernel memory",
        "temporary workspace files",
        "scientific discovery",
        "research breakthrough",
        "peer reviewed study",
        "clinical trial results",
        "new species discovered",
        "space mission launched",
        "new planet discovered",
        "quantum computing breakthrough",
        "nuclear fusion breakthrough",
        "mixture of experts reasoning model",
        "speculative decoding",
        "AI agent orchestration",
        "multimodal reasoning model",
        "advanced chiplet packaging",
        "high bandwidth memory",
        "semiconductor foundry",
        "periscope camera",
        "LTPO display",
        "silicon carbon battery",
        "distributed tracing",
        "infrastructure as code",
        "GitHub Actions",
        "OpenTelemetry",
        "container escape vulnerability",
        "exposed Kubernetes control plane",
        "sovereign debt restructuring",
        "maritime dispute",
        "quantum error correction",
        "exoplanet atmosphere analysis",
        "official announcement",
        "government announced",
        "election results announced",
        "ceasefire agreement reached",
        "peace agreement signed",
        "sanctions announced",
        "central bank announced",
        "major policy change",
        "natural disaster confirmed",
        "outbreak confirmed"
    ]

    context_terms = [
        "announced", "announces", "announcement",
        "released", "release", "launch", "launched",
        "launches", "unveiled", "introduced",
        "revealed", "updated", "update", "version",
        "introduces", "introducing", "achieves", "achieved",
        "upgrade", "patch", "patched", "fix",
        "discovered", "discovery", "confirmed",
        "report", "reported", "reports",
        "study", "studies", "research", "researchers",
        "findings", "evidence", "analysis",
        "published", "publication", "peer reviewed",
        "deployed", "deployment", "rolled out",
        "available", "beta", "preview",
        "acquired", "acquisition", "merger",
        "funding", "investment", "partnership",
        "investigation", "incident", "breach",
        "attack", "exploited", "exploitation",
        "vulnerability", "security advisory",
        "warning", "alert", "response",
        "resigned", "elected", "approved",
        "rejected", "passed", "signed",
        "ceasefire", "sanctions", "summit",
        "election", "vote", "court ruling",
        "inflation", "forecast", "economic growth",
        "earthquake", "flood", "storm",
        "outbreak", "trial", "experiment",
        "breakthrough", "patent", "benchmark",
        "performance", "open source", "documentation",
        "feature", "technology", "product",
        "company", "government", "official"
    ]

    spam_phrases = [
        "comment yes", "comment below", "check your dms",
        "giving away", "to a random person",
        "like, retweet and comment", "like retweet and comment",
        "follow me to win", "follow to win", "giveaway",
        "first 100 only", "first 330 only",
        "like and share", "retweet to win",
        "dm me to claim", "free money",
        "make money fast", "limited time offer",
        "use my referral", "earn cash"
    ]

    is_spam = any(contains_term(term) for term in spam_phrases)
    is_ad = any(contains_term(term) for term in AD_TERMS)

    unique_matches = sorted(set(matched_terms))
    strong_matches = [
        phrase for phrase in strong_phrases
        if contains_term(phrase)
    ]
    context_matches = [
        term for term in context_terms
        if contains_term(term)
    ]

    words = re.findall(r"\b[a-z0-9][a-z0-9'-]*\b", normalized)
    word_count = len(words)

    meaningful_matches = [
        term for term in unique_matches
        if term not in weak_terms
    ]


    # Evidence-weighted screening score, not a probability.
    score = 0

    # Strong, specific technical or news phrases.
    score += min(len(strong_matches) * 35, 50)

    # Distinct meaningful topic signals.
    score += min(len(meaningful_matches) * 15, 40)

    # Generic keyword matches contribute very little.
    score += min(len(unique_matches) * 2, 6)

    # Announcement, discovery, release and reporting context.
    event_terms = {
        "announced", "announces", "released", "release",
        "introduces", "introducing", "achieves", "achieved",
        "unveiled", "launches", "discovered", "confirmed",
        "breakthrough", "findings", "report", "study"
    }

    event_matches = [
        term for term in context_matches
        if term in event_terms
    ]

    score += min(len(event_matches) * 15, 15)

    other_context = [
        term for term in context_matches
        if term not in event_terms
    ]

    score += min(len(other_context) * 5, 10)

    # Recognize comparisons across AI model-serving tools.
    serving_tools = {"ollama", "vllm", "sglang"}
    serving_matches = {
        tool for tool in serving_tools
        if contains_term(tool)
    }
    if len(serving_matches) >= 2:
        score += 10

    # Reward enough text to establish context, without
    # penalizing concise and informative headlines.
    if word_count >= 7:
        score += 5

    # Recognize product arrival announcements only with AI or technology context.
    arrival_announcement = bool(
        re.search(r"\b(?:is here|are here|has arrived|have arrived)\b", normalized)
    )
    has_product_context = (
        "AI & Machine Learning" in categories
        or "Technology News" in categories
    )
    if arrival_announcement and has_product_context:
        score += 20

    if is_ad or is_spam:
        score = 0

    score = min(score, 100)

    if is_ad:
        decision = "IGNORE_AD"
    elif is_spam:
        decision = "IGNORE_SPAM"
    elif score >= 70:
        decision = "REVIEW_RELEVANT"
    elif score >= 35:
        decision = "NEEDS_AI_REVIEW"
    else:
        decision = "LOW_RELEVANCE"

    return {
        "categories": categories,
        "matched_terms": unique_matches,
        "strong_matches": strong_matches,
        "context_matches": context_matches,
        "word_count": word_count,
        "relevance_score": score,
        "score_type": "heuristic_screening_not_probability",
        "is_likely_ad": is_ad,
        "is_likely_spam": is_spam,
        "decision": decision
    }

def analyze_screen():
    print("Switch to Reddit or X within 10 seconds...")
    for remaining in range(10, 0, -1):
        print(remaining)
        time.sleep(1)
    screenshot = capture_screen()
    text = extract_text(screenshot)
    classification = classify_text(text)

    result = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "screenshot": str(screenshot),
        "ocr_engine": "Tesseract 5",
        "language": "eng",
        "extracted_text": text,
        **classification
    }

    output_file = OUTPUT_DIR / "latest_analysis.json"
    output_file.write_text(
        json.dumps(result, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    print("\n========== SCREEN ANALYSIS ==========")
    print("Categories:", classification["categories"])
    print("Matched keywords:", classification["matched_terms"])
    print("Relevance:", classification["relevance_score"], "/ 100")
    print("Decision:", classification["decision"])
    print("\nExtracted text:\n")
    print(text)
    print("\nSaved:", output_file)


if __name__ == "__main__":
    try:
        analyze_screen()
    except Exception as error:
        print("Analysis error:", error)
