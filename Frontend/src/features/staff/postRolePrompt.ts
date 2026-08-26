import type { ConfirmOptions } from '@/components/ui';
import type { RoleSuggestion } from '@/api/admin.api';

/**
 * The question a post change now asks — «Посада „X“ за замовчуванням дає „Y“».
 *
 * «Довідник посад» has always stored a default bundle per post, and until
 * 26.08.2026 exactly one caller read it: registration. Move somebody from
 * «Пакувальник» to «Бригадир» afterwards and the dictionary said they get a
 * foreman's rights while the account kept the packer's (audit M-3).
 *
 * Applying it silently was the other wrong answer — a post edit is not a
 * rights edit, and the two must not become the same button. So every screen
 * that saves a post asks this, and grants nothing unless it is answered yes.
 *
 * One builder rather than three sentences: the dossier, the worker card and
 * the mobile roster all change posts, and a rule the plant learns on one
 * screen has to read the same on the other two.
 */
export function postRoleConfirm(suggestion: RoleSuggestion): ConfirmOptions {
    return {
        title: 'Застосувати права посади?',
        message:
            `Посада «${suggestion.spec_label}» за замовчуванням дає «${suggestion.role_label}». ` +
            `Зараз у людини «${suggestion.current_role_label}». ` +
            'Права зміняться, а активний сеанс цієї людини завершиться — ' +
            'наступного разу вона зайде вже з новими правами. ' +
            'Посаду вже збережено, це окрема дія.',
        confirmLabel: 'Так, застосувати',
        cancelLabel: 'Залишити права як є',
    };
}
