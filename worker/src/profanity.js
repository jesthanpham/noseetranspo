// Word list for the comment filter. Plain lowercase letters, no accents.
// Matched as whole words (see guards.js), never as substrings, apart from CONTAINS.
// English first, then French (Ottawa is bilingual), then slurs.

export const WORDS = [
  // English swearing and abuse
  "fuck", "fucker", "fuckers", "fucking", "fucked", "fucks", "fuckin", "fuk", "fck", "fuq", "phuck", "phuk", "phucker", "phucking", "phucked", "motherfucker", "motherfucking", "mofo", "fuckwit", "fuckface", "fuckhead",
  "shit", "shits", "shite", "shyt", "shitty", "shitting", "bullshit", "horseshit", "dipshit", "shithead", "shitface", "shitshow",
  "ass", "asshole", "assholes", "arse", "arsehole", "dumbass", "jackass", "smartass", "fatass",
  "bitch", "biatch", "biotch", "bitches", "bitchy", "bitching", "sonofabitch",
  "bastard", "bastards", "dick", "dicks", "dickhead", "cock", "cocks", "cocksucker", "prick", "pricks",
  "cunt", "cunts", "twat", "twats", "pussy", "pussies", "wanker", "wankers", "wank", "bollocks", "bugger", "tosser",
  "slut", "sluts", "slutty", "whore", "whores", "skank", "skanks", "douche", "douchebag", "douchebags",
  "jizz", "cumshot", "dildo", "blowjob", "handjob", "porn", "tits", "titties", "boner", "anal",
  "stfu", "gtfo", "kys", "piece of shit", "kill yourself", "go die",
  // French (France and Quebec)
  "merde", "merdique", "putain", "pute", "putes", "salope", "salopes", "salaud", "salauds", "connard", "connards", "connasse", "conasse", "conne",
  "enculer", "encule", "enculee", "enculeur", "niquer", "nique", "foutre", "bordel", "batard", "batards", "couilles", "couillon",
  "cul", "chier", "chiant", "chiante", "branleur", "branler", "fdp", "ntm", "ferme ta gueule", "ta gueule", "va te faire foutre",
  "tabarnak", "tabarnac", "tabarnouche", "calisse", "calice", "crisse", "criss", "osti", "ostie", "esti", "estie", "sacrament", "mange donc de la merde",
  "trou de cul", "tete de noeud", "pissou", "maudit chien", "ciboire",
  // slurs
  "nigger", "niggers", "nigga", "niggas", "faggot", "faggots", "fag", "fags", "dyke", "dykes", "kike", "kikes", "spic", "spics",
  "chink", "chinks", "gook", "gooks", "wetback", "wetbacks", "coon", "coons", "tranny", "trannies", "shemale",
  "retarded", "paki", "pakis", "towelhead", "raghead", "beaner", "beaners", "sandnigger", "redskin", "squaw", "negre", "negresse", "bougnoule", "youpin", "pede", "tapette",
];

// Unmistakable enough to catch even when glued to other letters ("fuckyou"). Kept tiny on purpose:
// anything shorter or ambiguous ("snigger" is rewritten first in profanity-check.js, "cunt" inside "Scunthorpe") is whole-word only.
export const CONTAINS = ["fuck", "nigga", "nigger", "faggot"];
