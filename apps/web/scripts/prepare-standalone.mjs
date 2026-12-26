import { cpSync, mkdirSync } from "node:fs";

mkdirSync(".next/standalone/.next", { recursive: true });
cpSync(".next/static", ".next/standalone/.next/static", { recursive: true });

// Next bundles the font and icons but does not include their distribution notices.
const licenses = ".next/standalone/public/licenses";
mkdirSync(licenses, { recursive: true });
cpSync("node_modules/@fontsource-variable/public-sans/LICENSE", `${licenses}/public-sans.txt`);
cpSync("node_modules/lucide-react/LICENSE", `${licenses}/lucide.txt`);
