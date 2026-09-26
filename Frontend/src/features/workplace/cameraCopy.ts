/**
 * The three ways the cabinet's camera cannot open, each its own sentence and
 * each naming the way round it («П-10»). A button that does nothing when the
 * camera is refused is the one outcome this screen must not have.
 */

/** No `navigator.mediaDevices`: an http address, or a browser too old for a camera in a page. */
export const CAMERA_UNAVAILABLE = 'Камера тут недоступна — введіть код стола.';

/** The person, or the browser's settings, said no. */
export const CAMERA_DENIED =
    'Доступ до камери заборонено. Дозвольте його в налаштуваннях браузера або введіть код стола.';

/** Anything else — busy in another app, no camera at all — named by the browser's own error. */
export const cameraFailed = (name: string): string => `Камера не відкрилася: ${name}`;

export const AIM_HINT = 'Наведіть камеру на QR-код на наклейці стола.';
