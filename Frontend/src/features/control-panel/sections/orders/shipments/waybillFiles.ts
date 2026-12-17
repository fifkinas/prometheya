/**
 * The files of a waybill picked in the register's form («ЗВ-16», plan P-215).
 *
 * Each picked file becomes its own line with its own state, so one refused
 * file never hides the others. A phone photo is scaled in the browser to
 * 2 560 px on its long side (a sheet stays readable and the upload stays
 * small); a PDF goes as it is. The server's ceiling is 10 MiB a file and it
 * reads the type from the bytes; the checks here only say it before the press.
 */

import { FILE_TOO_LARGE, ORDER_FILE_MAX_BYTES } from '@/api/orders.api';

import { fileSize } from '../words';

/** The long side a photo is scaled to. */
export const PHOTO_LONG_SIDE = 2560;
/** The JPEG quality of a scaled photo: a printed sheet stays sharp at it. */
const PHOTO_QUALITY = 0.85;

export const NOT_A_WAYBILL = 'Файл має бути PDF або фото.';

/** «Прийнято» / «Не прийнято» before the press; the sending states after it. */
export type WaybillFileState = 'ready' | 'refused' | 'sending' | 'saved';

export interface WaybillFile {
    key: string;
    /** What goes to the server: the photo after scaling, the PDF as picked. */
    file: File;
    /** «1,2 МБ, PDF» / «фото, зменшено до 2 560 px, 0,9 МБ». */
    line: string;
    state: WaybillFileState;
    /** Why it was refused, by this form or by the server. */
    reason: string | null;
}

export const STATE_WORDS: Record<WaybillFileState, string> = {
    ready: 'Прийнято',
    refused: 'Не прийнято',
    sending: 'Надсилається',
    saved: 'Збережено',
};

const isPdf = (file: File) =>
    file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf');
const isPhoto = (file: File) => file.type.startsWith('image/');

/** «skan.heic» → «skan.jpg»: a scaled photo is a JPEG whatever it was picked as. */
function asJpegName(name: string): string {
    const dot = name.lastIndexOf('.');
    return `${dot > 0 ? name.slice(0, dot) : name}.jpg`;
}

/**
 * The photo scaled to `PHOTO_LONG_SIDE` on its long side, as a JPEG; null when
 * it is already that small or the browser cannot draw it (it then goes as
 * picked, and the server reads its bytes).
 */
export async function shrinkPhoto(file: File): Promise<File | null> {
    if (typeof createImageBitmap !== 'function' || typeof document === 'undefined') return null;
    let bitmap: ImageBitmap;
    try {
        bitmap = await createImageBitmap(file);
    } catch {
        return null;
    }
    try {
        const long = Math.max(bitmap.width, bitmap.height);
        if (long <= PHOTO_LONG_SIDE) return null;
        const scale = PHOTO_LONG_SIDE / long;
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        const context = canvas.getContext('2d');
        if (!context) return null;
        context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise<Blob | null>((resolve) =>
            canvas.toBlob(resolve, 'image/jpeg', PHOTO_QUALITY),
        );
        if (!blob) return null;
        return new File([blob], asJpegName(file.name), { type: 'image/jpeg' });
    } finally {
        bitmap.close();
    }
}

/** One picked file as its line: scaled when it is a large photo, checked, described. */
export async function prepareWaybillFile(file: File, key: string): Promise<WaybillFile> {
    if (!isPdf(file) && !isPhoto(file)) {
        return { key, file, line: fileSize(file.size), state: 'refused', reason: NOT_A_WAYBILL };
    }
    let sent = file;
    let line = `${fileSize(file.size)}, PDF`;
    if (isPhoto(file)) {
        const scaled = await shrinkPhoto(file);
        sent = scaled ?? file;
        line = scaled
            ? `фото, зменшено до ${PHOTO_LONG_SIDE.toLocaleString('uk-UA')} px, ${fileSize(sent.size)}`
            : `фото, ${fileSize(sent.size)}`;
    }
    if (sent.size > ORDER_FILE_MAX_BYTES) {
        return { key, file: sent, line, state: 'refused', reason: FILE_TOO_LARGE };
    }
    return { key, file: sent, line, state: 'ready', reason: null };
}
