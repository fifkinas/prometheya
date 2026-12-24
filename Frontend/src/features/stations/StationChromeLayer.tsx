import type { StationView } from '@/api/production.api';
import { Modal } from '@/components/ui';
import { WHERE_THE_TABLE_PASSWORD_IS_SET } from '@/features/auth/signInWords';
import { StationLoginModal } from '@/features/workplace/StationLoginModal';
import { StationOccupiedModal } from '@/features/workplace/StationOccupiedModal';

import { StationButton } from './StationButton';
import { StationCabinet } from './StationCabinet';
import type { ChromeState, StationChrome } from './stationChrome';
import StationLoginQrCard from './StationLoginQrCard';

/**
 * The windows the frame opens, drawn once beside whichever frame is up: the
 * cabinet, the occupied table's question, «QR входу» and «Увійти паролем».
 */
export function StationChromeLayer({
    chrome,
    view,
}: {
    chrome: StationChrome & { state: ChromeState };
    view: StationView;
}) {
    const { badge, state, loginQr } = chrome;
    return (
        <>
            {chrome.cabinetOpen && (
                <StationCabinet
                    code={chrome.code}
                    view={view}
                    onClose={chrome.closeCabinet}
                    onAskPin={() => state.setLoginOpen(true)}
                />
            )}

            {badge.occupant && (
                <StationOccupiedModal
                    isOpen
                    tableLabel={view.workplace.label_uk}
                    occupant={badge.occupant}
                    occupantChanged={badge.occupantChanged}
                    pending={badge.pending}
                    onCancel={badge.cancel}
                    onDisplace={badge.displace}
                />
            )}

            <Modal
                isOpen={state.qrOpen}
                onClose={() => state.setQrOpen(false)}
                stationMotion
                title={`Вхід за стіл «${view.workplace.label_uk}»`}
                size="md"
                footer={
                    <div className="flex flex-wrap justify-end gap-3">
                        <StationButton size="header" onClick={chrome.openLogin}>
                            Увійти паролем
                        </StationButton>
                        <StationButton size="header" onClick={() => state.setQrOpen(false)}>
                            Закрити
                        </StationButton>
                    </div>
                }
            >
                {loginQr ? (
                    <StationLoginQrCard qr={loginQr} />
                ) : (
                    <p className="text-st-body text-ink-muted">
                        Код входу з телефону ще не надійшов. Увійдіть паролем.
                    </p>
                )}
                {/* «СК-55», E10: right above «Увійти паролем» in the footer. */}
                <p className="mt-4 text-st-body text-ink-muted">
                    {WHERE_THE_TABLE_PASSWORD_IS_SET}
                </p>
            </Modal>

            <StationLoginModal
                isOpen={state.loginOpen}
                onClose={() => state.setLoginOpen(false)}
                code={chrome.code}
                tableLabel={view.workplace.label_uk}
            />
        </>
    );
}
