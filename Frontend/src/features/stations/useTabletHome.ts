import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { ApiError, NetworkError } from '@/api/client';
import { productionApi } from '@/api/production.api';

import { beatFacts, loadOutbox } from './scanOutbox';
import { stationErrorText } from './stationErrors';
import { readHomedCode, recordTabletMove, writeHomedCode } from './stationHoming';
import { ShellSilentError, tabletCarrier } from './tabletShell';
import { readTablet, runTabletCommand, TABLET_BEAT_MS } from './useTabletBeat';

/**
 * A tablet on the bare `/station` asks the server where it belongs («СК-38»,
 * the owner 04.11.2026, plan P-62).
 *
 * Fully Kiosk's start URL is one constant on every tablet, so the table cannot
 * live there: it lives in the kiosk cookie (`tbl`), which only the server reads.
 * The question is the beat itself, `POST /station/tablet-beat`, whose answer
 * names the tablet and the table. One round trip, and the same request is what
 * keeps an unbound tablet on «Пристрої» while it waits for a table.
 *
 * A bound tablet writes its homed code and opens its table. An unbound one stays
 * here and keeps beating: the move from «Пристрої» arrives on a beat like any
 * command. The page holds no cookie at all: 401, the lock card.
 *
 * The homed code is only for when nobody answers: a tablet rebooted during an
 * outage still reaches its table, and its scans wait in the outbox («СК-20»).
 * It is asked only before the first answer, so a Wi-Fi blip does not walk an
 * unbound tablet to a table somebody typed long ago.
 */

export type TabletHome =
    | { state: 'asking' }
    | { state: 'unbound'; name: string; kioskId: string | null }
    | { state: 'locked'; sentence: string }
    | { state: 'refused'; sentence: string }
    | { state: 'unreachable'; sentence: string };

/** What an unbound tablet says, for the person standing in front of it. */
export function unboundTabletText(name: string): string {
    return `Планшет «${name}» ще не закріплений за столом - закріпіть його на «Пристрої → Планшети»`;
}

/**
 * No answer at all. The screen's next line says that the tablet asks again by
 * itself, so this one never says «спробуйте ще раз», as the request's own does.
 */
const NO_ANSWER = "Немає зв'язку із сервером. Перевірте Wi-Fi на планшеті.";

export function useTabletHome(): { home: TabletHome; askAgain: () => void } {
    const navigate = useNavigate();
    const [home, setHome] = useState<TabletHome>({ state: 'asking' });
    const beatNow = useRef<(() => Promise<void>) | null>(null);

    useEffect(() => {
        let stopped = false;
        let inFlight = false;
        let answered = false;
        const handled = new Set<string>();
        // «СК-56»: the scans this tablet still holds from a table it showed
        // before, read so the beat says their true count to «Пристрої» (where
        // «Зняти кіоск» is refused while any are held).
        const held = loadOutbox();

        const go = (code: string) => void navigate(`/station/${code}`, { replace: true });

        const run = async (): Promise<void> => {
            if (inFlight || stopped) return;
            inFlight = true;
            try {
                // «Т-13b»: read through the carrier, and hand it the plan and the mark
                // here too — an unbound tablet in our shell still takes its orders.
                const carrier = tabletCarrier();
                await held;
                const body = { ...(await readTablet(carrier)), ...beatFacts() };
                const answer = await productionApi.tabletHomeBeat(body);
                answered = true;
                carrier.follow(answer.screen, answer.shell_mark);
                let moved = false;
                for (const command of answer.commands) {
                    if (handled.has(command.id)) continue;
                    handled.add(command.id);
                    await runTabletCommand(
                        null,
                        body.device_id,
                        command,
                        (toCode) => {
                            moved = true;
                            recordTabletMove(null, toCode);
                            go(toCode);
                        },
                        carrier,
                    );
                }
                if (moved || stopped) return;
                if (answer.bound !== null) {
                    writeHomedCode(answer.bound);
                    go(answer.bound);
                    return;
                }
                setHome({
                    state: 'unbound',
                    name: answer.name,
                    kioskId: answer.kiosk_id ?? null,
                });
            } catch (error) {
                // The shell has not named the tablet yet: the next beat asks again.
                if (stopped || error instanceof ShellSilentError) return;
                if (error instanceof ApiError && error.status === 401) {
                    setHome({ state: 'locked', sentence: stationErrorText(error) });
                } else if (error instanceof ApiError && error.status < 500) {
                    setHome({ state: 'refused', sentence: stationErrorText(error) });
                } else if (!answered) {
                    const kept = readHomedCode();
                    if (kept !== null) go(kept);
                    else
                        setHome({
                            state: 'unreachable',
                            sentence:
                                error instanceof NetworkError ? NO_ANSWER : stationErrorText(error),
                        });
                }
                // Answered before: a failed beat keeps the last good screen,
                // and the next one tries again.
            } finally {
                inFlight = false;
            }
        };

        beatNow.current = run;
        void run();
        const timer = setInterval(() => void run(), TABLET_BEAT_MS);
        return () => {
            stopped = true;
            clearInterval(timer);
            beatNow.current = null;
        };
    }, [navigate]);

    // The password went in: the next answer is the new cookie's.
    const askAgain = useCallback(() => void beatNow.current?.(), []);
    return { home, askAgain };
}
