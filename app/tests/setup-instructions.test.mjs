import assert from 'node:assert/strict';
import { access } from 'node:fs/promises';
import { test } from 'node:test';
import { setupInstructions } from '../src/lib/setup-instructions.js';

for (const client of ['codex', 'claude']) {
  for (const [platform, providerSkills] of [
    ['ios', ['setup-app-store-reports']],
    ['android', ['setup-google-play-reports']],
    ['both', ['setup-app-store-reports', 'setup-google-play-reports']]
  ]) {
    test(`${client} ${platform} onboarding explicitly loads only the selected store skills`, async () => {
      const instructions = setupInstructions({ client, platform });
      assert.deepEqual(instructions.requiredSkills, ['setup', ...providerSkills]);
      for (const skill of instructions.requiredSkills) {
        await access(new URL(`../../packages/installtally-ai-plugin/skills/${skill}/SKILL.md`, import.meta.url));
        assert.ok(instructions.prompt.includes(skill));
      }
      const other = platform === 'ios' ? 'setup-google-play-reports' : platform === 'android' ? 'setup-app-store-reports' : null;
      if (other) assert.ok(!instructions.prompt.includes(other));
      assert.match(instructions.install, /InstallTally\/installtally-ai-plugins/);
      assert.match(instructions.install, /plugin (?:add|install) installtally@installtally/);
      assert.match(instructions.prompt, /If a required InstallTally skill is unavailable, stop/);
      assert.match(instructions.prompt, /Do not substitute a generic/);
      assert.match(instructions.prompt, /do not add an SDK/);
      assert.match(instructions.prompt, /Do not change active ads or budgets/);
      assert.match(instructions.prompt, /Use the official local MCP companion/);
      assert.match(instructions.prompt, /no saved reader.*prepare-store-access/);
      assert.match(instructions.prompt, /Do not open a browser/);
      if (client === 'claude') assert.ok(instructions.prompt.startsWith('/installtally:setup'));
      else assert.match(instructions.prompt, /setup skill from the official InstallTally plugin/);
    });
  }
}

for (const client of ['codex', 'claude']) {
  test(`${client} defaults to automatic platform discovery and immediate skill routing`, () => {
    const instructions = setupInstructions({ client });
    assert.deepEqual(instructions.requiredSkills, ['setup']);
    assert.match(instructions.prompt, /Automatically detect/);
    assert.match(instructions.prompt, /both.*both.*store IDs/i);
    assert.match(instructions.prompt, /Preserve.*explicit.*previously selected/i);
    assert.match(instructions.prompt, /immediately load.*setup-app-store-reports.*setup-google-play-reports/i);
    assert.match(instructions.prompt, /no saved reader.*prepare-store-access/);
    assert.doesNotMatch(instructions.prompt, /First ask whether|only after I choose/);
    assert.equal(instructions.prompt, setupInstructions({ client, platform: 'auto' }).prompt);
    assert.equal(instructions.prompt, setupInstructions({ client, platform: 'ask' }).prompt);
  });
}

for (const client of ['codex', 'claude']) {
  test(`${client} viewer onboarding loads doctor and does not authorize store setup`, () => {
    const instructions = setupInstructions({ client, platform: 'both', readOnly: true });
    assert.deepEqual(instructions.requiredSkills, ['doctor']);
    assert.match(instructions.prompt, /read-only/);
    assert.doesNotMatch(instructions.prompt, /setup-app-store-reports|setup-google-play-reports/);
  });
}

test('unknown clients and platforms cannot silently select another setup', () => {
  assert.throws(() => setupInstructions({ client: 'other', platform: 'both' }));
  assert.throws(() => setupInstructions({ client: 'codex', platform: 'windows' }));
});
