import { useMutation, useQueryClient } from '@tanstack/react-query';

import { devicesApi, type StationPage, type TableRef } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, useToast } from '@/components/ui';
import TablePicker from '@/features/hall/TablePicker';
import { stationErrorText } from '@/features/stations/stationErrors';

import {
    PAGES_UNAVAILABLE,
    PAGE_NOT_MATCHED,
    PAGE_NOT_SEEN,
    MOVE_SENT,
    BIND_SENT,
    NOT_BOUND,
    boundLine,
    driftLine,
    outboxLine,
    storageLine,
    pageLine,
    quietLine,
} from './words';

/**
 * The table a PC's page shows, and «Перенести на стіл…» («О-4b» door 2).
 *
 * The table picker of «Я-21» in the row, not a modal: a pick is the press,
 * and the press only sends; the page moves itself on its next beat, within a minute, and the
 * line says «надіслано» until that beat reports the new table — the durable
 * proof a toast would not be. A refusal (a table somebody holds, Redis down)
 * is the server's sentence in a toast, and the choice stays for a second try.
 *
 * Disabled with its reason when there is nothing to move: Redis cannot say
 * where the page is, the page has not beaten for three minutes, or a move is
 * already on its way. While pages beat that no PC row matched by address
 * (every page, through the NAT hairpin, until split DNS), «not seen» would be
 * false: the row then sends the reader to «Сторінки без ПК у списку».
 *
 * A page on the bare `/station` («О-4c») is seen and knows no table: its line
 * says «ПК ще не знає свого столу», and every active table is offered,
 * because there is no current table to leave out. This is the first seat of
 * a PC whose scanner never homed it.
 *
 * A page that beats at a seated table which has scanned nothing for 45
 * minutes says «сканів немає N хв» under its line («СК-26b»): the page is
 * alive and the scanner is not reaching it, which nothing else on the panel
 * can show.
 *
 * «СК-20»: a page still holding scans the server has not taken says
 * «Стіл w1_0: 3 у черзі», and one whose clock is more than two minutes off
 * says by how much — the server stores a scan at the page's own time.
 *
 * «СК-28»: a seated page says whether its kiosk cookie is bound to the table
 * it shows — «Закріплений за столом «X»», or what an unbound PC loses with
 * «Закріпити за столом «X»» beside it. The press sends the page a move to
 * its own table; the beat that takes it re-binds the cookie, and the line
 * says «Закріплення надіслано» until then.
 *
 * «СК-29»: both presses name the kiosk identity the row showed (and the bind
 * its table); a row that has changed since is refused with the server's
 * sentence and re-read. The identity itself is printed by the row's owner
 * (`PcGroup`, «Сторінки без ПК у списку»), under the address.
 */
export default function PageMove({
    subject,
    page,
    available,
    tables,
    move,
    unmatchedPages = false,
    canCreate = false,
}: {
    /** What the field is about, for its accessible name: the PC's name or the page's address. */
    subject: string;
    page: StationPage | null;
    available: boolean;
    tables: readonly TableRef[];
    /** «СК-29»: `kioskId` is the identity the row showed, sent so the server can refuse a stale row. */
    move: (toCode: string, kioskId: string | null) => Promise<unknown>;
    /** Pages beat that no PC row matched by address — «Сторінки без ПК у списку». */
    unmatchedPages?: boolean;
    /** «Я-21»: the picker's «Створити стіл…» needs the right to make tables. */
    canCreate?: boolean;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();

    // «СК-29»: a refused press re-reads the row as well — «Рядок ПК оновився»
    // means the row on screen is not the page any more.
    const reread = () => void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });
    const bind = useMutation({
        mutationFn: (seen: StationPage & { code: string }) =>
            devicesApi.bindPage(seen.device_id, {
                kiosk_id: seen.kiosk_id ?? null,
                code: seen.code,
            }),
        onSuccess: reread,
        onError: (error) => {
            toast.error(stationErrorText(error), 8000);
            reread();
        },
    });

    const pending = Boolean(page?.move_to);
    // A move to the table the page already shows is the bind on its way.
    const binding = pending && page?.move_to === page?.code;
    const reason = !available
        ? PAGES_UNAVAILABLE
        : page === null
          ? unmatchedPages
              ? PAGE_NOT_MATCHED
              : PAGE_NOT_SEEN
          : null;
    const blocked = reason !== null || pending;
    const quiet = page && reason === null ? quietLine(page) : null;
    const queued = page && reason === null ? outboxLine(page) : null;
    const drift = page && reason === null ? driftLine(page) : null;
    // «СК-56» (P-236a D3): whether the page's browser keeps its stored scans.
    const storage = page && reason === null ? storageLine(page.storage_persisted) : null;
    const seated =
        page !== null && reason === null && page.code !== null
            ? { ...page, code: page.code }
            : null;
    const bound = seated ? boundLine(seated) : null;

    return (
        <div className="flex flex-col gap-2">
            <span className={reason ? 'text-sm text-ink-muted' : 'text-sm text-ink'}>
                {reason ?? (page ? pageLine(page) : '')}
            </span>
            {quiet && <span className="text-sm font-semibold text-warning">{quiet}</span>}
            {queued && <span className="text-sm font-semibold text-ink">{queued}</span>}
            {drift && <span className="text-sm font-semibold text-warning">{drift}</span>}
            {storage && <span className="text-sm text-ink-muted">{storage}</span>}
            {seated && bound && <span className="text-sm text-ink">{bound}</span>}
            {seated && !bound && !binding && (
                <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-warning">{NOT_BOUND}</span>
                    <Button
                        variant="outline"
                        size="sm"
                        disabled={pending}
                        isLoading={bind.isPending}
                        onClick={() => bind.mutate(seated)}
                    >
                        {`Закріпити за столом «${seated.label_uk ?? seated.code}»`}
                    </Button>
                </div>
            )}
            {pending && (
                <span role="status" className="text-sm font-semibold text-ink">
                    {binding ? BIND_SENT : MOVE_SENT}
                </span>
            )}
            <div className="min-w-0 max-w-md">
                <TablePicker
                    label={page?.code ? 'Перенести на стіл…' : 'Поставити на стіл…'}
                    deviceKind="pc"
                    deviceName={`ПК ${subject}`}
                    currentCode={page?.code ?? null}
                    fallback={tables}
                    canCreate={canCreate}
                    disabled={blocked}
                    onPut={(toCode) => move(toCode, page?.kiosk_id ?? null)}
                    swap={
                        page
                            ? {
                                  ownId: page.device_id,
                                  onSwap: (withId, toCode) =>
                                      devicesApi.swap({
                                          kind: 'pc',
                                          device_id: page.device_id,
                                          with_id: withId,
                                          to_code: toCode,
                                          kiosk_id: page.kiosk_id ?? null,
                                      }),
                              }
                            : undefined
                    }
                />
            </div>
        </div>
    );
}
