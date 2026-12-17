import type {
    WorkerRequest,
    WorkerRequestFile,
    WorkerRequestKind,
    WrittenKind,
} from '@/api/payments.schema';
import { bundleVersion } from '@/features/control-panel/changes/changesCodes';

/**
 * Every word of «Звернення» («ЗК», P-180 and its amendment 1) a person reads,
 * in one place: the form, the own list, the home read and the office panel
 * draw from here, so a topic is never called two things on two screens. The
 * server keeps its own copy for Telegram and the journal
 * (`services/worker_requests.py` `KIND_LABELS`).
 */

/** The topics of the form, in the order the pictures draw them. */
export const TOPICS: readonly WrittenKind[] = ['bug', 'pay', 'other'];

export const KIND_TITLES: Record<WorkerRequestKind, string> = {
    payout: 'Виплата',
    raise: 'Підвищення ставки',
    dispute: 'Оскарження дня',
    pay: 'Питання про оплату',
    other: 'Інше',
    bug: 'Помилка в програмі',
};

/** D2c: the press names the addressee. */
export const SEND_LABELS: Record<WrittenKind, string> = {
    bug: 'Надіслати програмісту',
    pay: 'Надіслати питання про оплату',
    other: 'Надіслати керівництву',
};

export const WHY_NO_TEXT = 'Напишіть текст - тоді звернення можна надіслати.';
export const FILE_HINT = 'До 5 файлів. Фото до 10 МБ, відео до 50 МБ.';
export const MESSAGE_MAX = 2000;
export const FILES_MAX = 5;

const PHOTO_MAX_BYTES = 10 * 1024 * 1024;
const VIDEO_MAX_BYTES = 50 * 1024 * 1024;

export const isWritten = (kind: WorkerRequestKind): kind is WrittenKind =>
    kind === 'bug' || kind === 'pay' || kind === 'other';

/** The pay asks of the phone's «Оплата» tab: the three old ones and the written fourth. */
export const PAY_KINDS: readonly WorkerRequestKind[] = ['payout', 'raise', 'dispute', 'pay'];

/** D2a: «Прочитає: Програміст.» / «Прочитають: Директор, HR-Менеджер.» — posts, never names. */
export function readersLine(posts: readonly string[] | undefined): string {
    if (!posts || posts.length === 0) return 'Зараз цю тему не читає жодна посада.';
    return posts.length === 1 ? `Прочитає: ${posts[0]}.` : `Прочитають: ${posts.join(', ')}.`;
}

const KYIV_PARTS = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
});

function kyivParts(iso: string): Record<string, string> | null {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return null;
    return Object.fromEntries(KYIV_PARTS.formatToParts(at).map((part) => [part.type, part.value]));
}

/** «05.12 о 14:02», in the plant's time whatever clock the phone keeps. */
export function moment(iso: string | null | undefined): string {
    if (!iso) return '';
    const p = kyivParts(iso);
    return p ? `${p.day}.${p.month} о ${p.hour}:${p.minute}` : iso;
}

/** «14:02» — the hour the words left (D6a: «Текст надіслано о 14:02.»). */
export function clock(iso: string | null | undefined): string {
    if (!iso) return '';
    const p = kyivParts(iso);
    return p ? `${p.hour}:${p.minute}` : iso;
}

export type RequestState = 'sent' | 'read' | 'answered';

/** D8: the three states of the author's list, each a line with its moment. */
export function stateOf(request: WorkerRequest): { state: RequestState; words: string } {
    if (request.status !== 'open') {
        return { state: 'answered', words: `Відповідь ${moment(request.resolved_at)}` };
    }
    if (request.seen_at) return { state: 'read', words: `Прочитано ${moment(request.seen_at)}` };
    return { state: 'sent', words: `Надіслано ${moment(request.created_at)}` };
}

/** D8a: the two ends of a written request, by kind; the pay kinds keep the live words. */
export const VERDICTS: Record<WrittenKind, { resolved: string; declined: string }> = {
    bug: { resolved: 'Виправлено', declined: 'Не помилка' },
    other: { resolved: 'Погоджено', declined: 'Відмовлено' },
    pay: { resolved: 'Виконано', declined: 'Відхилено' },
};

/** D8a: the office's presses carry the answer with them. */
export const ANSWER_PRESSES: Record<WrittenKind, { resolve: string; decline: string }> = {
    bug: { resolve: 'Виправлено - відповісти', decline: 'Не помилка - відповісти' },
    other: { resolve: 'Погодити й відповісти', decline: 'Відмовити й відповісти' },
    pay: { resolve: 'Виконано - відповісти', decline: 'Відхилити й відповісти' },
};

export const NO_ANSWER_TEXT = 'Без тексту відповіді звернення не закривається.';

/** D4: the hand-over presses, and the line a handed request carries. */
export const HAND_PRESSES: Record<WrittenKind, string> = {
    bug: 'Передати програмісту',
    other: 'Передати керівництву',
    pay: 'Передати тим, хто веде оплату',
};
const HANDED_TO: Record<WrittenKind, string> = {
    bug: 'програмісту',
    other: 'керівництву',
    pay: 'тим, хто веде оплату',
};

/** «Шевченко Н. М.» — the office person who passed it on, never the author. */
export function shortName(full: string): string {
    const [surname, ...rest] = full.trim().split(/\s+/);
    if (!surname) return full;
    const initials = rest.map((word) => `${word.charAt(0).toUpperCase()}.`).join(' ');
    return initials ? `${surname} ${initials}` : surname;
}

/** «Передано програмісту 05.12 о 09:20 — Шевченко Н. М.» */
export function handedLine(request: WorkerRequest): string | null {
    if (!request.handed_at || !request.handed_by_name || !isWritten(request.kind)) return null;
    return `Передано ${HANDED_TO[request.kind]} ${moment(request.handed_at)} - ${shortName(request.handed_by_name)}`;
}

/** «68 МБ», «2,4 МБ» — as the server writes it in its refusals. */
export function megabytes(bytes: number): string {
    const mb = bytes / (1024 * 1024);
    return mb >= 10 ? `${Math.round(mb)} МБ` : `${mb.toFixed(1).replace('.', ',')} МБ`;
}

/** «0:14» */
export function duration(ms: number | null | undefined): string | null {
    if (ms == null || ms < 0) return null;
    const seconds = Math.round(ms / 1000);
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** «Фото 2», «Відео · 0:14» — a tile's name; the phone's own file name stays in the label. */
export function fileTitle(file: WorkerRequestFile, all: readonly WorkerRequestFile[]): string {
    if (file.kind === 'video') {
        const length = duration(file.duration_ms);
        return length ? `Відео · ${length}` : 'Відео';
    }
    const photos = all.filter((f) => f.kind === 'photo');
    return `Фото ${photos.indexOf(file) + 1}`;
}

/** «2 фото, 1 відео» */
export function filesCount(photos: number, videos: number): string {
    return [photos > 0 && `${photos} фото`, videos > 0 && `${videos} відео`]
        .filter(Boolean)
        .join(', ');
}

export type PickedKind = 'photo' | 'video';

/** What a picked file is, by what the phone says; the server checks the bytes again. */
export function pickedKind(file: File): PickedKind | null {
    if (/^video\/(mp4|webm|quicktime)$/i.test(file.type) || /\.(mp4|webm)$/i.test(file.name)) {
        return 'video';
    }
    if (/^image\/(jpeg|png|webp)$/i.test(file.type) || /\.(jpe?g|png|webp)$/i.test(file.name)) {
        return 'photo';
    }
    return null;
}

const HEIC =
    'Фото у форматі HEIC не приймається. У налаштуваннях камери виберіть «Найбільш сумісний» формат або надішліть знімок екрана.';

/**
 * D6a: the refusal a picked file earns before a byte is sent — the server's
 * own sentences (`services/request_files.py`), so the phone does not spend a
 * worker's mobile data on a file the plant would refuse anyway.
 */
export function refusalOf(file: File): string | null {
    if (/^image\/hei[cf]$/i.test(file.type) || /\.hei[cf]$/i.test(file.name)) return HEIC;
    if (file.size === 0) return 'Файл порожній - виберіть інший.';
    const kind = pickedKind(file);
    if (kind === null) {
        return 'Такий файл не приймається: додайте фото (JPEG, PNG, WebP) або відео (MP4, WebM).';
    }
    if (kind === 'photo' && file.size > PHOTO_MAX_BYTES) {
        return `Фото не надіслано: файл ${megabytes(file.size)}, а можна до 10 МБ. Зменште фото або надішліть знімок екрана.`;
    }
    if (kind === 'video' && file.size > VIDEO_MAX_BYTES) {
        return `Відео не надіслано: файл ${megabytes(file.size)}, а можна до 50 МБ. Зніміть коротше відео або додайте фото.`;
    }
    return null;
}

/** D10: the labels of what a bug report carries by itself. */
export const CONTEXT_LABELS: Record<string, string> = {
    version: 'Версія програми',
    page: 'Сторінка',
    table: 'Стіл',
    browser: 'Браузер',
    screen: 'Екран',
    online: 'Зв’язок',
};

export function contextValue(value: unknown): string {
    if (value === true) return 'є';
    if (value === false) return 'немає';
    return String(value);
}

const BROWSERS: readonly (readonly [RegExp, string])[] = [
    [/Edg\/(\d+)/, 'Edge'],
    [/Firefox\/(\d+)/, 'Firefox'],
    [/Chrome\/(\d+)/, 'Chrome'],
    [/Version\/(\d+).*Safari/, 'Safari'],
];
const SYSTEMS: readonly (readonly [RegExp, string])[] = [
    [/Android (\d+)/, 'Android'],
    [/OS (\d+)_\d+ like Mac/, 'iOS'],
];

/** «Chrome 142, Android 14» — the browser and the system, never the whole user-agent string. */
export function browserName(agent: string): string {
    const versioned = (table: readonly (readonly [RegExp, string])[]) => {
        for (const [pattern, name] of table) {
            const found = pattern.exec(agent);
            if (found) return `${name} ${found[1]}`;
        }
        return null;
    };
    const browser = versioned(BROWSERS) ?? 'Браузер';
    const system =
        versioned(SYSTEMS) ??
        (agent.includes('Windows')
            ? 'Windows'
            : agent.includes('Linux')
              ? 'Linux'
              : agent.includes('Mac OS X')
                ? 'macOS'
                : null);
    return system ? `${browser}, ${system}` : browser;
}

/**
 * D10: what a bug report carries by itself, shown before sending — the app's
 * version, the page, the browser, the screen, the connection. Never a name, a
 * token or a cookie; the server keeps only these keys again.
 */
export function bugContext(page: string): Record<string, string | boolean> {
    return {
        version: bundleVersion(),
        page,
        browser: browserName(navigator.userAgent),
        screen: `${window.innerWidth} × ${window.innerHeight}`,
        online: navigator.onLine,
    };
}
