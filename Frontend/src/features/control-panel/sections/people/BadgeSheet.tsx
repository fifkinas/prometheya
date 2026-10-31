import { QRCodeSVG } from 'qrcode.react';
import { createPortal } from 'react-dom';

import type { BadgeSheet as IssuedSheet } from '@/api/admin.api';

import { badgeName, sheetPages, type SheetItem } from './badgeSheetLayout';

const PRINT_CSS = `
@media print {
  @page { size: A4 portrait; margin: 15.15mm 7.21mm; }
  html, body { background: white !important; height: auto !important; overflow: visible !important; }
  body > *:not(.badge-print) { display: none !important; }
  .badge-print { display: block !important; }
  .badge-print-page { break-after: page; page-break-after: always; }
  .badge-print-page:last-child { break-after: auto; page-break-after: auto; }
}
`;

function Card({ item }: { item: SheetItem }) {
    return (
        <div
            data-testid="badge-card"
            className="flex h-[38.1mm] w-[63.5mm] items-center gap-[2.5mm] overflow-hidden border-[0.1mm] border-line px-[2.5mm] text-ink"
        >
            {/* 26 mm with a two-module margin: 25 digits are a version-1
                symbol (21 modules), so the symbol itself is 21,8 mm and a
                module 1 mm — the scanner's 20 mm floor with room to spare.
                No title: an accessible name would put nothing useful in the
                tree, and the code must not appear in the page as text. */}
            <QRCodeSVG
                value={item.code}
                level="M"
                marginSize={2}
                size={256}
                aria-hidden="true"
                className="h-[26mm] w-[26mm] shrink-0"
            />
            <div className="flex min-w-0 flex-col gap-[1mm]">
                <span className="text-[7pt] font-semibold uppercase text-ink-muted">Прометея</span>
                <span className="text-[11pt] font-semibold leading-tight">
                    {badgeName(item.full_name)}
                </span>
                {item.post_label && (
                    <span className="text-[8pt] leading-tight text-ink-muted">
                        {item.post_label}
                    </span>
                )}
            </div>
        </div>
    );
}

/**
 * «Т-8»: one issued sheet on A4 — the layout and its reasons are in
 * `badgeSheetLayout.ts`.
 *
 * The sheet itself, portalled under `body` and hidden on screen: only the
 * print dialog sees it, and nothing else on the page prints with it.
 */
export default function BadgeSheet({ sheet }: { sheet: IssuedSheet }) {
    const pages = sheetPages(sheet.items);
    return (
        <>
            <style>{PRINT_CSS}</style>
            {createPortal(
                <div className="badge-print hidden bg-canvas">
                    {pages.map((page, index) => (
                        <section
                            key={index}
                            data-testid="badge-page"
                            aria-label={`Аркуш №${sheet.sheet_no}, сторінка ${index + 1}`}
                            className="badge-print-page grid w-[195.58mm] grid-cols-[repeat(3,63.5mm)] grid-rows-[repeat(7,38.1mm)] gap-x-[2.54mm]"
                        >
                            {page.map((item, slot) =>
                                item ? (
                                    <Card key={item.worker_id} item={item} />
                                ) : (
                                    <div key={`empty-${slot}`} data-testid="badge-slot-empty" />
                                ),
                            )}
                        </section>
                    ))}
                </div>,
                document.body,
            )}
        </>
    );
}
