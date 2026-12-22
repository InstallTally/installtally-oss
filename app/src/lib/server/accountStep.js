/** What to say after a step that adds another Google account. */
/** @param {string|null} problem @param {string|null} email The account you are signed in to. */
export function accountStep(problem, email) {
  if (problem === 'added') return { ok: true, message: 'Done. Both accounts can now open the workspaces you chose, and so can the AI clients you selected.' };
  if (problem === 'same_account') return { ok: false, message: `You are already signed in ${email ? 'as ' + email : 'with that account'}. Choose a different Google account.` };
  if (problem === 'unknown_account') return { ok: false, message: 'That Google account has not used InstallTally yet, so it has no workspaces to add. Choose another account.' };
  if (problem === 'expired') return { ok: false, message: 'Time ran out, so nothing was shared. Add the other account again.' };
  if (problem === 'failed') return { ok: false, message: 'The Google account could not be confirmed. Please try again.' };
  return null;
}
