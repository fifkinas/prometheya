import { kyivClock, kyivDayClock, kyivISODate } from '../../production/kyivClock';
import type { DraftStatus } from './draftEngine';
import type { DraftFields } from './useOrderDraft';

/**
 * Whether a form is worth a draft («ЗВ-8»): a customer, a line, the customer's
 * number or a note. The customer the form fills in by itself is nobody's
 * typing, and a term or a tick alone names nothing a person could look for in
 * the list.
 */
export function isWorthKeeping(fields: DraftFields, defaultCustomer: string): boolean {
    const customer = fields.customer.trim();
    return (
        (customer !== '' && customer !== defaultCustomer.trim()) ||
        fields.lines.length > 0 ||
        fields.external_number.trim() !== '' ||
        fields.note.trim() !== ''
    );
}

/** «о 13:40» today, «13.12 о 13:40» on another day. */
function savedMoment(at: string, today: string): string {
    return kyivISODate(at) === today ? `о ${kyivClock(at)}` : kyivDayClock(at);
}

/** A sentence with exactly one full stop at its end, so the next one can follow it. */
const sentence = (text: string): string => `${text.trim().replace(/[.!]+$/, '')}.`;

/**
 * The line beside «Нове замовлення»: saved and when, saving, or not saved and
 * why. Null while there is nothing to save. «Збережено» is said only of text
 * the server has taken.
 */
export function draftStatusWords(status: DraftStatus, today: string): string | null {
    switch (status.kind) {
        case 'idle':
            return null;
        case 'saving':
            return 'Зберігаємо чернетку';
        case 'saved':
            return `Чернетку збережено ${savedMoment(status.at, today)}`;
        case 'failed': {
            // The request's own reason ends with «спробуйте ще раз», and this
            // copy goes by itself: the line says one of the two, not both.
            if (status.offline && status.kept) {
                return 'Чернетку не збережено: немає звʼязку із сервером. Вона є в цьому браузері й збережеться сама, коли звʼязок повернеться.';
            }
            const said = `Чернетку не збережено. ${sentence(status.reason)}`;
            return status.kept ? `${said} Вона є лише в цьому браузері.` : said;
        }
    }
}
