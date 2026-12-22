/** Client-specific plugin installation and explicit skill routing for onboarding. */
export const PLUGIN_VERSION = '0.1.9';

/** @param {{client:string,platform?:string,readOnly?:boolean}} options */
export function setupInstructions({ client, platform = 'auto', readOnly = false }) {
  if (!['codex', 'claude'].includes(client) || !['auto', 'ask', 'ios', 'android', 'both'].includes(platform)) {
    throw new Error('Unsupported setup client or platform');
  }
  const install = client === 'claude'
    ? 'claude plugin marketplace add InstallTally/installtally-ai-plugins\nclaude plugin install installtally@installtally'
    : 'codex plugin marketplace add InstallTally/installtally-ai-plugins\ncodex plugin add installtally@installtally';
  const update = client === 'claude'
    ? 'claude plugin marketplace update installtally\nclaude plugin update installtally@installtally'
    : 'codex plugin marketplace upgrade installtally\ncodex plugin add installtally@installtally';
  const workflow = readOnly ? 'doctor' : 'setup';
  const entry = client === 'claude' ? `/installtally:${workflow}`
    : `Load and follow the ${workflow} skill from the official InstallTally plugin.`;
  const missing = 'If a required InstallTally skill is unavailable, stop before that workflow and tell me to install or update the official InstallTally plugin and start a new session. Do not substitute a generic workflow.';
  if (readOnly) return { install, update, requiredSkills: ['doctor'], prompt: `${entry}\nRun InstallTally doctor for this app. Inspect this repository for its real store IDs and read the matching app’s configuration, links and report evidence. Keep this check read-only; do not create apps, links, imports or provider connections. Do not open a browser or start a login flow. Report missing inputs and the next action for the workspace owner. Never request provider keys in chat or change active ads or budgets. ${missing}` };
  // Keep old panel links using "ask" compatible with automatic discovery.
  const automatic = ['auto', 'ask'].includes(platform);
  const selected = automatic
    ? 'Automatically detect the available platforms from this repository’s real store IDs and the matching registered app. Preserve my explicit or previously selected scope. Otherwise set up both when both have verified store IDs, or the single verified platform. Ask only if the target or store IDs conflict, multiple apps match or no reliable platform evidence is available; do not ask for a platform choice when the scope is clear.'
    : {
    ios: 'Set up iOS.', android: 'Set up Android.', both: 'Set up both iOS and Android.'
  }[platform];
  const providerSkills = [
    ...(['ios', 'both'].includes(platform) ? ['setup-app-store-reports'] : []),
    ...(['android', 'both'].includes(platform) ? ['setup-google-play-reports'] : [])
  ];
  const routing = automatic
    ? 'After identifying the scope, immediately load and follow the matching provider skills: setup-app-store-reports for iOS and setup-google-play-reports for Android. Use each matched skill’s private handoff and verification workflow; do not wait for a redundant platform confirmation.'
    : `For store-report setup, load and follow these InstallTally skills: ${providerSkills.join(' and ')}. Use each selected skill’s private handoff and verification workflow.`;
  return { install, update, requiredSkills: ['setup', ...providerSkills],
    prompt: `${entry}\nSet up or resume this app in InstallTally. ${selected} Inspect this repository for its real store IDs. ${routing} When a selected store has no saved reader, load and follow prepare-store-access before asking for finished credential files. Reuse existing approval for the exact file, provider identity and destination; ask only for missing inputs or action-specific authorization. ${missing} Use the official local MCP companion for private credential transfer and the existing authorized owner MCP connection. Do not open a browser, customer panel, provider console or login URL. Never read provider keys into model context or send them as MCP arguments. If existing authorization, provider access or a required MCP capability is missing, report the exact blocker without a browser fallback. List existing products, links and report sources first; reuse matching configuration and ask only for missing inputs or permissions. Keep aggregate measurement; do not add an SDK. Create a missing test campaign link only for ready destinations. If Apple pt is missing, explain how to get a campaign link from App Store Connect; do not invent it. Never request provider keys in chat. Report which skills you loaded, what is ready, what is waiting and the next action; verify actual imported data. Do not change active ads or budgets, upload customer records, or invent installation counts.` };
}
