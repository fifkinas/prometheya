import { expect, test } from '@playwright/test';

import { desk, phone, readSeed } from './fixtures.ts';

test('an instruction published for a post reaches a worker of that post, and raw HTML stays text', async ({
    browser,
}) => {
    const seed = readSeed();
    const title = `e2e_Інструкція для зварника ${String(Date.now())}`;
    const inlineHtml = 'Тег у тексті: <b>e2e_жирний</b> кінець.';
    const blockHtml = '<script>window.__e2eInjected = true</script>';
    const body = ['Перевірте стрічку перед зварюванням.', '', inlineHtml, '', blockHtml].join('\n');

    // The director writes it in the panel and publishes it for «Зварник».
    // «Р-27» pass 3a: «Інструкції» is a tab of the section «Виробництво»; a
    // section or a tab with something unread carries «нове» in its name.
    const admin = await desk(browser, seed.people.admin.cookie);
    await admin.goto('/control-panel');
    await admin
        .getByRole('navigation', { name: 'Розділи панелі' })
        .getByRole('link', { name: /^Виробництво/ })
        .click();
    await admin
        .getByRole('tablist', { name: 'Розділ «Виробництво»' })
        .getByRole('tab', { name: /^Інструкції/ })
        .click();
    await admin.getByRole('button', { name: 'Нова інструкція' }).click();

    const editor = admin.getByRole('dialog', { name: 'Нова інструкція' });
    await editor.getByLabel('Назва').fill(title);
    await editor.getByLabel('Посада').selectOption({ label: 'Зварник' });
    await editor.getByLabel('Текст').fill(body);
    // The switch's checkbox is visually hidden under its track, so it is
    // flipped the way a person does it: by its label.
    const published = editor.getByRole('switch', { name: 'Опубліковано' });
    await editor.getByText('Опубліковано', { exact: true }).click();
    await expect(published).toBeChecked();
    await editor.getByRole('button', { name: 'Зберегти' }).click();

    await expect(admin.getByText(`Інструкцію «${title}» створено`)).toBeVisible();
    // The editor reopens on the saved instruction, published.
    await expect(
        admin
            .getByRole('dialog', { name: 'Редагувати інструкцію' })
            .getByRole('switch', { name: 'Опубліковано' }),
    ).toBeChecked();

    // A welder opens the cabinet's instructions: since «Р-27» pass 2 a line at
    // the foot of the «Стіл» card on «Сьогодні», no longer a tab. They land on
    // his own post.
    const reader = await phone(browser, seed.people.reader.cookie);
    await reader.goto('/');
    await reader
        .getByRole('region', { name: 'Стіл' })
        .getByRole('button', { name: 'Інструкції' })
        .click();
    await expect(reader.getByLabel('Посада')).toHaveValue('welder');
    await reader.getByRole('button', { name: title }).click();

    await expect(reader.getByRole('heading', { name: title })).toBeVisible();
    await expect(reader.getByText('Перевірте стрічку перед зварюванням.')).toBeVisible();
    // The markup arrives as the characters it is made of, and nothing runs.
    await expect(reader.getByText(inlineHtml, { exact: true })).toBeVisible();
    // A block of HTML becomes a bare text node beside the paragraphs, so this
    // one is matched as a substring of its container.
    await expect(reader.getByText(blockHtml)).toBeVisible();
    await expect(reader.locator('b', { hasText: 'e2e_жирний' })).toHaveCount(0);
    const dom = await reader.evaluate(() => ({
        injected: (window as unknown as { __e2eInjected?: unknown }).__e2eInjected,
        scripts: [...document.querySelectorAll('script')].filter((s) =>
            (s.textContent ?? '').includes('__e2eInjected'),
        ).length,
    }));
    expect(dom).toEqual({ injected: undefined, scripts: 0 });

    await admin.context().close();
    await reader.context().close();
});
