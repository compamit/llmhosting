import { join } from 'node:path';
import { expect, test } from '@playwright/test';

test('visual evidence shows OCR text, source highlights, and document context', async ({ page }) => {
  const directory = process.env.ARCHITECT_OCR_FIXTURES;
  test.skip(!directory, 'Generate visual fixtures with scripts/local.ps1 test.');
  const user = `ocr-${crypto.randomUUID().slice(0, 8)}`;
  await page.goto('/');
  await page.getByRole('button', { name: 'Create an account' }).click();
  await page.getByRole('textbox', { name: 'Username' }).fill(user);
  await page.getByRole('textbox', { name: 'Email' }).fill(`${user}@example.test`);
  await page.getByLabel('Password').fill('fixture-password-for-test');
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('textbox', { name: 'Desired solution' }).fill('Assess application support demand.');
  await page.getByRole('button', { name: 'Create workspace' }).click();

  const cases = [
    { name: 'scanned.pdf', value: '80', location: /page 1.*scan true/, context: 'Service desk volume' },
    { name: 'embedded.pdf', value: '90', location: /page 1.*image 1/, context: 'Figure A. Weekend shift' },
    { name: 'embedded.docx', value: '70', location: /block 3.*section block 1.*row 1.*cell 1/, context: 'Figure B. Staffing excerpt' },
    { name: 'standalone.png', value: '60', location: /image 1/, context: null },
  ];
  await page.getByLabel('Select evidence files').setInputFiles(cases.map(({ name }) => join(directory!, name)));
  await expect(page.getByText('Completed', { exact: true })).toHaveCount(4, { timeout: 90_000 });
  await page.getByRole('button', { name: 'Save and proceed to evidence review' }).click();
  await page.getByText(/^Raw source snippets/).click();
  const inspector = page.locator('.review-panel').filter({ has: page.getByRole('heading', { name: 'Citation & snippet' }) });
  for (const fixture of cases) {
    await page.getByRole('button', { name: new RegExp(fixture.name.replace('.', '\\.')) }).click();
    const query = page.getByRole('textbox', { name: 'Search source excerpts' });
    await query.fill(fixture.value);
    await expect(inspector.getByText(`Expected active users: ${fixture.value}`, { exact: true })).toBeVisible();
    await expect(inspector.getByText(fixture.location)).toBeVisible();
    await expect(inspector.getByText(/OCR transcription/)).toBeVisible();
    const image = inspector.getByRole('img', { name: 'Visual evidence preview' });
    await expect.poll(() => image.evaluate((node: HTMLImageElement) => node.naturalWidth)).toBeGreaterThan(0);
    await expect(inspector.locator('.ocr-highlight')).toBeVisible();
    if (fixture.context) await expect(inspector.getByText(fixture.context, { exact: false })).toBeVisible();
  }
  await page.getByRole('button', { name: '3. Workload & Demand' }).click();
  await page.getByRole('button', { name: 'Propose from evidence' }).click();
  await expect(page.getByRole('radio', { name: /80 users/ })).toBeVisible();
});
