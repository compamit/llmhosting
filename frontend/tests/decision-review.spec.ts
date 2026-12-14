import { expect, test } from '@playwright/test';

test('review decision cards, inspect a graph citation, and select a model', async ({ page }) => {
  const user = `decisions-${crypto.randomUUID().slice(0, 8)}`;
  await page.goto('/');
  await page.getByRole('button', { name: 'Create an account' }).click();
  await page.getByRole('textbox', { name: 'Username' }).fill(user);
  await page.getByRole('textbox', { name: 'Email' }).fill(`${user}@example.test`);
  await page.getByLabel('Password').fill('fixture-password-for-test');
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('textbox', { name: 'Desired solution' }).fill('Assess application support.');
  await page.getByRole('button', { name: 'Create workspace' }).click();
  await page.getByLabel('Select evidence files').setInputFiles({
    name: 'scope.txt', mimeType: 'text/plain',
    buffer: Buffer.from('Application support\nMonthly ticket volume: 30000\nWorkload: Invoice processing\nObservation window: 176 hours\n30,000–35,000 invoices per month\n'),
  });
  await expect(page.getByText('Completed', { exact: true })).toBeVisible({ timeout: 30_000 });
  await page.getByRole('button', { name: 'Save and proceed to evidence review' }).click();
  await expect(page.getByRole('heading', { name: 'Monthly ticket volume' })).toBeVisible({ timeout: 40_000 });
  await expect(page.getByRole('heading', { name: 'Extracted values' })).toBeHidden();
  const confirm = page.getByRole('button', { name: 'Confirm all high-confidence facts' });
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(confirm).toBeDisabled();
  await page.getByRole('button', { name: 'Visualize knowledge graph' }).click();
  const graph = page.getByRole('region', { name: 'Knowledge graph' });
  const concepts = graph.getByRole('combobox', { name: 'Inspect graph concept' });
  await expect(concepts.locator('option').filter({ hasText: 'Invoice processing' })).toHaveCount(1);
  await graph.getByRole('button', { name: 'Zoom in' }).press('Enter');
  await graph.getByRole('button', { name: 'Reset graph view' }).press('Enter');
  await concepts.selectOption({ label: 'Monthly intake volume' });
  await expect(page.getByRole('heading', { name: 'Citation & snippet' })).toBeVisible();
  await expect(page.locator('.inspector pre')).toContainText('Monthly ticket volume: 30000');
  await page.getByRole('button', { name: '5. Model Stack & Routing' }).click();
  await page.getByRole('button', { name: 'Browse model and hosting catalog' }).click();
  await page.getByRole('textbox', { name: 'Search catalog' }).fill('haiku');
  await page.getByRole('button', { name: 'Use claude-haiku-4-5' }).click();
  await expect(page.getByRole('textbox', { name: 'Model ID or revision' })).toHaveValue('claude-haiku-4-5');
  await page.getByRole('button', { name: '6. Pipeline & Infra Sizing' }).click();
  await expect(page.getByRole('spinbutton', { name: 'Input USD per million tokens' })).toHaveValue('1');
  await page.getByRole('button', { name: 'Explain One-time deployment cost (USD)' }).click();
  await expect(page.getByRole('dialog', { name: 'One-time deployment cost (USD)' })
    .getByRole('button', { name: 'Fill typical value' })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: '3. Workload & Demand' }).click();
  await page.getByRole('button', { name: 'Propose from evidence' }).click();
  const volume = page.locator('.metric-row').filter({ hasText: '30,000–35,000 invoices/month' });
  await volume.getByRole('button', { name: 'Use this volume' }).click();
  await expect(page.getByRole('spinbutton', { name: 'Observed business units in the window' })).toHaveValue('32500');
  await expect(page.getByRole('spinbutton', { name: 'Observation window (seconds)' })).toHaveValue('633600');
  await page.getByRole('button', { name: 'Calculate and save scenario' }).click();
  await expect(page.getByText('Saved workload citations (6)')).toBeVisible();
  await page.getByRole('button', { name: '2D Workflow DAG' }).click();
  await page.getByRole('button', { name: 'Show saved calculation links' }).click();
  await expect(page.getByRole('group', { name: 'Edge from step3 to step8' })).toBeVisible();
  await page.locator('.react-flow__node').getByRole('button', { name: /Lifecycle TCO/ }).press('Enter');
  const lineage = page.getByRole('region', { name: 'Saved calculation lineage' });
  await expect(lineage.getByRole('heading', { name: 'Monthly cost calculation' })).toBeVisible();
  const expectedCase = lineage.locator('details[open]');
  await expect(expectedCase.getByText('Observation window: 176 hours', { exact: true })).toBeVisible();
  await expect(expectedCase.getByText('30,000–35,000 invoices per month', { exact: true })).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(lineage).toBeHidden();
  await page.getByRole('navigation', { name: 'Right-sizing stages' }).getByRole('button', { name: 'Demand & service levels' }).press('Enter');
  await page.getByRole('button', { name: 'Enable estate planning' }).click();
  await page.getByRole('button', { name: 'Propose from evidence' }).click();
  await page.locator('.metric-row').filter({ hasText: '30,000–35,000 invoices/month' })
    .getByRole('button', { name: 'Add cited volume to estate' }).click();
  await page.getByRole('button', { name: 'Calculate and save scenario' }).click();
  await expect(page.getByRole('heading', { name: 'Workload estate demand' })).toBeVisible();
  await page.getByText('View linked sources', { exact: true }).click();
  await expect(page.getByText('30,000–35,000 invoices per month', { exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: '5. Model Stack & Routing' }).click();
  await page.getByRole('combobox', { name: 'Deployment mode' }).selectOption('self_hosted');
  await page.getByRole('textbox', { name: 'Search catalog' }).fill('Qwen2.5-7B-Instruct');
  await page.getByRole('button', { name: 'Use Qwen2.5-7B-Instruct', exact: true }).click();
  await page.getByRole('button', { name: '6. Pipeline & Infra Sizing' }).click();
  await expect(page.getByRole('combobox', { name: 'Reference cloud GPU instance' }).locator('option[value="g7e.2xlarge"]')).toHaveCount(1);
  await page.getByRole('combobox', { name: 'Reference cloud GPU instance' }).selectOption('g7e.2xlarge');
  await page.getByRole('button', { name: 'Calculate and save scenario' }).click();
  await expect(page.getByRole('meter', { name: 'Peak VRAM usage in GiB' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'GPU pools and supporting platform' })).toBeVisible();
});
