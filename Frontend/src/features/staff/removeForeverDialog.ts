import type { ConfirmOptions } from '@/components/ui';

/**
 * «Пішов Петро» → «Пішов». Names are stored surname first throughout.
 *
 * The whole name would be the safer challenge and the wrong one: a person
 * confirming a delete has the row in front of them and would copy it back
 * word for word without reading either word.
 */
function surnameOf(fullName: string): string {
    return fullName.trim().split(/\s+/)[0] ?? fullName.trim();
}

/**
 * The one question both people-lists ask before erasing somebody for good.
 *
 * «Архів» and «Не пройшли стажування» became two screens on 12.09.2026, and
 * they take the same irreversible action from two places. A second copy of
 * this sentence would drift from the first, and the half that drifted would
 * be the half about money — what the payroll workbook keeps, what the payments
 * screens lose, and the refusal that comes back while a day is still unpaid.
 *
 * The typed surname is the house rule for a delete no screen can undo:
 * confirming is otherwise the same gesture as the one that opened the dialog,
 * made by the same finger a moment later, so the dialog asks for the one thing
 * a reflex cannot supply — the name of who is about to go, read off the row.
 *
 * The last line says «повернути цю людину», not «повернути з архіву»: one of
 * the two lists is not an archive and the owner asked that nothing there be
 * called one.
 */
export function removeForeverDialog(person: {
    full_name: string;
    unique_code: string;
}): ConfirmOptions {
    return {
        title: `Видалити ${person.full_name} назавжди?`,
        message:
            `Картка зникне без сліду, а табельний номер ${person.unique_code} ` +
            `звільниться — його зможе отримати новачок. ` +
            `У зведенні зарплати за минулі зміни залишиться знеособлений рядок ` +
            `«Видалений працівник», але сама людина зникне з екранів оплати: ` +
            `її відпрацьовані дні та виплати там більше не знайти. ` +
            `Якщо за нею є неоплачені дні, сервер відмовить у видаленні — ` +
            `спершу закрийте виплату в «Оплаті». ` +
            `Повернути цю людину після цього неможливо.`,
        requireText: surnameOf(person.full_name),
        confirmLabel: 'Видалити назавжди',
        danger: true,
    };
}
