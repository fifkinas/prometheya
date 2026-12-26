import type { QueryClient } from '@tanstack/react-query';
import { Workbox } from 'workbox-window';

import { isUnattendedRoute } from '@/App/unattendedRoutes';
import { openDialogCount, subscribeDialogs } from '@/components/ui/dialogStack';
import { bundleVersion } from '@/features/control-panel/changes/changesCodes';
import { log } from '@/lib/log';
import { onTransfersIdle, transfersHold } from '@/lib/transfers';

/**
 * The site updates itself («Ю-7», the owner, 23.10.2026: why can the site
 * not update and reload by itself?).
 *
 * A new build is applied by the app at the first SAFE moment, never by a
 * question: the tab is hidden (nobody sees the reload), or nobody has touched
 * it for `UPDATE_IDLE_MS` — with no dialog open, no write in flight and no
 * half-typed field. Until 23.10.2026 a person had to tap «Оновити зараз», and
 * a phone or a panel nobody navigated kept the old build for days. Since
 * 31.10.2026 nothing on screen mentions an update at all — no line, no
 * banner, no button (the owner: «оставить 60 секунд»); a dialog left open
 * simply holds the build back until it is closed. Since 14.12.2026 («Ю-7c»)
 * a file transfer in flight holds it back too, on a hidden tab as well, and
 * since 24.12.2026 («АУ-1») so does any write in flight.
 *
 * Registered by hand with `workbox-window` instead of the plugin's
 * `virtual:pwa-register`: the plugin's client reloads every tab on
 * `controlling` and that listener cannot be switched off — the reload under a
 * half-filled form of 28.08.2026. Here each tab decides for itself: the one
 * that applied the build reloads at once (it was safe a moment ago), every
 * other tab the new worker takes over waits for its own safe moment.
 */

/** Idle time before an attended screen may reload under the person. */
export const UPDATE_IDLE_MS = 60_000;
/**
 * The same on a screen nobody stands at (kiosk, station). Not zero: a
 * scanner types its keystrokes as input, so a station never reloads mid-scan.
 */
export const UPDATE_IDLE_UNATTENDED_MS = 10_000;
/** How often the worker looks for a new build while the tab is visible. */
export const UPDATE_CHECK_MS = 5 * 60_000;
/** How often a waiting build re-reads the rule when no signal arrives. */
export const UPDATE_TICK_MS = 5_000;

const ACTIVITY_DEBOUNCE_MS = 1_000;
/** A second chunk failure this soon after a reload is left to the error screen. */
const PRELOAD_RELOAD_GUARD_MS = 10_000;
const PRELOAD_RELOAD_KEY = 'prometheya.preloadReloadAt';

export interface ReloadSafety {
    hidden: boolean;
    unattended: boolean;
    idleMs: number;
    openDialogs: number;
    /**
     * Writes open or paused right now. They live in this page's memory only,
     * so one holds the reload on a hidden tab as well («АУ-1»): until
     * 24.12.2026 a hidden station took a new build with scans still unsent.
     */
    mutating: number;
    typing: boolean;
    /**
     * «СК-21»: the station's scan outbox holds nothing. Its rows survive a
     * reload in IndexedDB, but a reload in the middle of a flush would cut a
     * send short and leave the next page to send it again — so a station with
     * scans still to deliver does not reload, hidden or not.
     */
    outboxEmpty: boolean;
    /**
     * «Ю-7c»: a file transfer is open, or the last one ended a moment ago and
     * the next file may follow (`lib/transfers.ts`). A reload cuts an upload
     * off and nothing is stored, so it holds the reload, hidden tab or not.
     * The 3D model lost to the deploy of 14.12.2026.
     */
    transferring: boolean;
}

/** The rule itself, pure so the table of cases can be tested on its own. */
export function isSafeToReload(s: ReloadSafety): boolean {
    if (!s.outboxEmpty) return false;
    if (s.transferring) return false;
    if (s.mutating > 0) return false;
    if (s.hidden) return true;
    const idleNeeded = s.unattended ? UPDATE_IDLE_UNATTENDED_MS : UPDATE_IDLE_MS;
    return s.idleMs >= idleNeeded && s.openDialogs === 0 && !s.typing;
}

/** How often a server's new build may set off a check for this tab's next one. */
export const SERVER_BUILD_CHECK_MS = 10_000;

// The station outbox's size, told by `scanOutbox.ts` on every change («СК-21»).
let outboxRows = 0;
let outboxChanged: (() => void) | null = null;

/** The station's scan outbox now holds `count` rows; an empty one may let a waiting build in. */
export function noteOutbox(count: number): void {
    const emptied = outboxRows > 0 && count === 0;
    outboxRows = count;
    if (emptied) outboxChanged?.();
}

let serverBuildSeen: ((buildId: string) => void) | null = null;

/**
 * The server named its build («СК-21»: `build_id` on the station channel's
 * `subscribed` and every `ping`). When it is not the build this tab runs, the
 * deploy has happened: the worker is asked for the new build at once instead
 * of at the next 5-minute check, and the «Ю-7» rules then decide the moment.
 * Does nothing before `startAppUpdates` has wired a worker.
 */
export function noteServerBuild(buildId: unknown): void {
    if (typeof buildId !== 'string' || buildId === '') return;
    serverBuildSeen?.(buildId);
}

/** Inputs whose value is not something a person typed. */
const NOT_TYPED = new Set([
    'button',
    'submit',
    'reset',
    'checkbox',
    'radio',
    'range',
    'color',
    'file',
    'hidden',
    'image',
]);

/** The focused element is a text field that already holds something. */
export function isTypingInto(el: Element | null): boolean {
    if (!el) return false;
    if (el instanceof HTMLTextAreaElement) return el.value !== '';
    if (el instanceof HTMLInputElement) return !NOT_TYPED.has(el.type) && el.value !== '';
    if (el.matches('[contenteditable]:not([contenteditable="false"])')) {
        return (el.textContent ?? '').trim() !== '';
    }
    return false;
}

const ACTIVITY_EVENTS = ['pointerdown', 'touchstart', 'keydown', 'wheel', 'input'] as const;

interface StartOptions {
    queryClient: QueryClient;
    /** The page reload; a test passes its own (jsdom cannot reload). */
    reload?: () => void;
}

/**
 * Wires the whole update path once, from `main.tsx`; returns the teardown
 * (used by the tests).
 */
export function startAppUpdates({
    queryClient,
    reload = () => window.location.reload(),
}: StartOptions): () => void {
    const cleanups: (() => void)[] = [];
    const listen = (
        target: EventTarget,
        type: string,
        fn: (event: Event) => void,
        options?: AddEventListenerOptions,
    ) => {
        target.addEventListener(type, fn, options);
        cleanups.push(() => target.removeEventListener(type, fn, options));
    };
    const stop = () => {
        for (const cleanup of cleanups.splice(0)) cleanup();
    };

    // A tab still on the old build may ask for a lazy chunk the deploy has
    // removed. The page is broken from here on, and the person has just
    // navigated, so no form is lost: reload at once — but only once in a
    // while, so a chunk missing on the server itself ends on the error
    // screen instead of a reload loop. Without a worker too: a tab open over
    // a deploy meets the same 404.
    listen(window, 'vite:preloadError', (event) => {
        let last = 0;
        try {
            last = Number(sessionStorage.getItem(PRELOAD_RELOAD_KEY)) || 0;
        } catch {
            // Storage blocked: the guard is a nicety, the reload is not.
        }
        if (Date.now() - last < PRELOAD_RELOAD_GUARD_MS) return;
        event.preventDefault();
        try {
            sessionStorage.setItem(PRELOAD_RELOAD_KEY, String(Date.now()));
        } catch {
            // As above.
        }
        reload();
    });

    // The same condition the plugin's `injectRegister: 'auto'` applied: no
    // worker on the dev server (there is no `devOptions`), none where the
    // browser has no service workers.
    if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return stop;

    /**
     * none — nothing new; waiting — a build waits for this tab's word;
     * applying — the word was given, the worker is taking over; stale —
     * another tab applied it and the worker now under this page is newer
     * than the code the page runs.
     */
    let pending: 'none' | 'waiting' | 'applying' | 'stale' = 'none';
    let appliedHere = false;
    let lastActivityAt = Date.now();
    let tick: ReturnType<typeof setInterval> | undefined;
    let debounce: ReturnType<typeof setTimeout> | undefined;
    let registration: ServiceWorkerRegistration | undefined;
    const hadController = navigator.serviceWorker.controller !== null;

    const wb = new Workbox('/sw.js', { scope: '/' });

    const stopTick = () => {
        clearInterval(tick);
        tick = undefined;
    };

    const applyNow = () => {
        if (pending === 'stale') {
            reload();
            return;
        }
        appliedHere = true;
        pending = 'applying';
        stopTick();
        wb.messageSkipWaiting();
    };

    const evaluate = () => {
        if (pending !== 'waiting' && pending !== 'stale') return;
        const now = Date.now();
        const safe = isSafeToReload({
            hidden: document.visibilityState === 'hidden',
            unattended: isUnattendedRoute(window.location.pathname),
            idleMs: now - lastActivityAt,
            openDialogs: openDialogCount(),
            mutating: queryClient.isMutating(),
            typing: isTypingInto(document.activeElement),
            outboxEmpty: outboxRows === 0,
            transferring: transfersHold(),
        });
        if (safe) applyNow();
    };

    const becomePending = (kind: 'waiting' | 'stale') => {
        pending = kind;
        tick ??= setInterval(evaluate, UPDATE_TICK_MS);
        evaluate();
    };

    const checkForUpdate = () => {
        registration?.update().catch((err: unknown) => {
            // Offline, or the server restarting mid-deploy: the next check retries.
            log.warn('[pwa] update check failed', err);
        });
    };

    wb.addEventListener('installed', (event) => {
        if (!event.isUpdate) log.info('[pwa] offline mode ready');
    });
    wb.addEventListener('waiting', () => {
        if (pending === 'none') becomePending('waiting');
    });
    wb.addEventListener('controlling', (event) => {
        // A worker taking a page it never controlled, and not as an update,
        // is the first install: the page already runs the newest code.
        if (!hadController && !event.isUpdate && !event.isExternal) return;
        if (appliedHere) {
            reload();
            return;
        }
        if (pending !== 'stale') becomePending('stale');
    });
    wb.addEventListener('activated', () => {
        // A page that loaded before any worker existed is never handed to
        // the new one, so `controlling` does not reach it.
        if (appliedHere && navigator.serviceWorker.controller === null) reload();
    });

    for (const type of ACTIVITY_EVENTS) {
        listen(
            window,
            type,
            () => {
                lastActivityAt = Date.now();
                if (pending !== 'waiting' && pending !== 'stale') return;
                clearTimeout(debounce);
                debounce = setTimeout(evaluate, ACTIVITY_DEBOUNCE_MS);
            },
            { capture: true, passive: true },
        );
    }
    listen(document, 'visibilitychange', () => {
        evaluate();
        if (document.visibilityState === 'visible') checkForUpdate();
    });
    listen(window, 'online', checkForUpdate);

    // «СК-21»: the server's own word that a new build is out. Checked at most
    // every SERVER_BUILD_CHECK_MS while it differs and nothing waits yet —
    // the frontend container may come up a little after the backend's.
    let serverCheckAt = 0;
    serverBuildSeen = (buildId) => {
        if (buildId === bundleVersion() || pending !== 'none') return;
        const now = Date.now();
        if (now - serverCheckAt < SERVER_BUILD_CHECK_MS) return;
        serverCheckAt = now;
        checkForUpdate();
    };
    outboxChanged = evaluate;
    cleanups.push(() => {
        serverBuildSeen = null;
        outboxChanged = null;
    });
    // «Ю-7c»: the transfers ending and settling may let a waiting build in.
    cleanups.push(onTransfersIdle(evaluate));
    cleanups.push(queryClient.getMutationCache().subscribe(evaluate));
    cleanups.push(subscribeDialogs(evaluate));

    const check = setInterval(() => {
        if (document.visibilityState === 'visible') checkForUpdate();
    }, UPDATE_CHECK_MS);
    cleanups.push(() => {
        clearInterval(check);
        stopTick();
        clearTimeout(debounce);
    });

    wb.register()
        .then((reg) => {
            registration = reg;
        })
        .catch((err: unknown) => log.warn('[pwa] registration failed', err));

    return stop;
}
