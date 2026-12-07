import { useEffect } from 'react';
import { QRCodeSVG } from 'qrcode.react';

import {
    ALL_DEVICES,
    GUIDE,
    PAPER_CARDS,
    START_GROUP,
    cardsOf,
    groupTitle,
    guideCardById,
    type GuideCard,
} from './guide';
import { GuidePicture } from './GuidePicture';
import { Actions, GuideSentenceLine, StepPicture } from './GuideViews';

/**
 * `/help/print` — the paper on the table («ПГ-5b», P-174 D7, q2 = «a»): three
 * A4 pages drawn from the same cards as the drawer and the phone, so the
 * wall cannot say one thing and the screen another.
 *
 * Page 1 is «Початок зміни» with the scanner's check code and the QR to the
 * phone's help; pages 2 and 3 are the twelve commonest problems
 * (`PAPER_CARDS`), six a page.
 *
 * The QR to the phone's help takes the address the page was opened on and
 * nothing else: never a value from the URL. Workers are taught to scan the
 * codes at their table, so a `?origin=` would let a crafted link print a
 * sheet whose code leads to a fake sign-in. `scripts/worker_guide/build.mjs`
 * opens the page at the plant's own address, serving every file from the
 * local build, to print the committed PDF.
 */
const PRINT_CSS = `
@page { size: A4 portrait; margin: 0; }
@media print {
  body > *:not(:has(.guide-print)) { display: none !important; }
}
.guide-print-page { break-after: page; page-break-after: always; }
.guide-print-page:last-child { break-after: auto; page-break-after: auto; }
`;

const PAGE =
    'guide-print-page mx-auto flex h-[297mm] w-[210mm] flex-col overflow-hidden bg-surface p-[12mm] text-ink';

export default function HelpPrint() {
    useEffect(() => {
        document.title = GUIDE.title;
    }, []);
    const helpUrl = `${window.location.origin}/help`;
    const steps = cardsOf(START_GROUP, ALL_DEVICES);
    const cards = PAPER_CARDS.map(guideCardById).filter(
        (card): card is GuideCard => card !== undefined,
    );

    return (
        <div className="guide-print flex flex-col gap-[8mm] bg-canvas py-[8mm] print:gap-0 print:py-0">
            <style>{PRINT_CSS}</style>

            <section className={PAGE} aria-label={groupTitle(START_GROUP)}>
                <h1 className="text-[28pt] leading-tight font-semibold">
                    {groupTitle(START_GROUP)}
                </h1>
                <ol className="mt-[5mm] grid grid-cols-2 gap-x-[6mm] gap-y-[4mm]">
                    {steps.map((step, index) => (
                        <li key={step.id} className="flex flex-col gap-[2mm]">
                            <div className="flex h-[44mm] justify-center">
                                <StepPicture card={step} fill="height" />
                            </div>
                            <p className="flex gap-[3mm] text-[11.5pt] leading-snug">
                                <span className="text-[18pt] leading-none font-semibold tnum">
                                    {index + 1}
                                </span>
                                <span>
                                    <span className="block font-semibold">{step.title}</span>
                                    {step.line}
                                </span>
                            </p>
                        </li>
                    ))}
                </ol>
                <div className="mt-auto grid grid-cols-2 gap-[5mm] pt-[4mm]">
                    <div className="flex items-center gap-[4mm] rounded-md border-2 border-ink p-[4mm]">
                        <div className="flex flex-col items-center gap-[1mm]">
                            <QRCodeSVG
                                value={GUIDE.checkCode}
                                size={110}
                                level="M"
                                marginSize={0}
                            />
                            <span className="text-[9pt] tnum">{GUIDE.checkCode}</span>
                        </div>
                        <h2 className="text-[16pt] font-semibold">Перевірка сканера</h2>
                    </div>
                    <div className="flex items-center gap-[4mm] rounded-md border-2 border-ink p-[4mm]">
                        <QRCodeSVG value={helpUrl} size={110} level="M" marginSize={0} />
                        <div className="flex min-w-0 flex-col gap-[1mm]">
                            <h2 className="text-[16pt] font-semibold">Допомога на телефоні</h2>
                            <p className="text-[10pt] break-all" data-testid="help-url">
                                {helpUrl}
                            </p>
                        </div>
                    </div>
                </div>
                <p className="mt-[4mm] text-[14pt] font-semibold">{GUIDE.last}</p>
            </section>

            {[cards.slice(0, 6), cards.slice(6, 12)].map((page, index) => (
                <section
                    key={index}
                    className={PAGE}
                    aria-label={`Якщо не працює, сторінка ${index + 2}`}
                >
                    <h1 className="text-[28pt] leading-tight font-semibold">Якщо не працює</h1>
                    <p className="mt-[1mm] text-[13pt]">
                        Спершу прочитайте екран — там названо причину.
                    </p>
                    {/* A row is as tall as its fullest card, never less; the
                        page's spare height is shared out after that, so no
                        card's last step is cut off under its border. */}
                    <div className="mt-[4mm] mb-[4mm] grid min-h-0 flex-1 grid-cols-2 grid-rows-[repeat(3,minmax(min-content,1fr))] gap-[4mm]">
                        {page.map((card) => (
                            <PaperCard key={card.id} card={card} />
                        ))}
                    </div>
                    <div className="mt-auto flex flex-col gap-[1mm] border-t-2 border-ink pt-[3mm] text-[12pt]">
                        <b>{GUIDE.last}</b>
                        <span>Інші випадки — на телефоні, за кодом на сторінці 1.</span>
                    </div>
                </section>
            ))}
        </div>
    );
}

/**
 * One problem on paper: group, title, the screen's sentence beside its
 * picture, the actions. A long sentence (the printer's refusal) takes the
 * card's width and the picture goes under it, as on the approved page.
 */
function PaperCard({ card }: { card: GuideCard }) {
    const sentence = card.sees?.[0];
    const picture = card.picture && card.picture.kind !== 'screen' ? card.picture : undefined;
    const long = (sentence?.text.length ?? 0) > 60;
    return (
        <article className="flex min-h-0 flex-col gap-[1.5mm] overflow-hidden rounded-md border border-line p-[3mm]">
            <p className="text-[7.5pt] font-semibold tracking-wide text-ink-muted uppercase">
                {groupTitle(card.group)}
            </p>
            <h2 className="text-[13pt] leading-tight font-semibold">{card.title}</h2>
            {card.first && <p className="text-[9.5pt] leading-snug font-semibold">{card.first}</p>}
            {(sentence || picture) && (
                <div className={`flex gap-[2mm] ${long ? 'flex-col' : 'items-center'}`}>
                    {sentence && card.look && (
                        <div className="min-w-0 flex-1 text-[9.5pt] leading-snug">
                            <GuideSentenceLine sentence={sentence} look={card.look} />
                        </div>
                    )}
                    {picture && (
                        <div
                            className={`flex shrink-0 justify-center ${long ? 'h-[22mm]' : 'h-[24mm]'}`}
                        >
                            <GuidePicture picture={picture} fill="height" />
                        </div>
                    )}
                </div>
            )}
            <Actions card={card} surface="paper" />
        </article>
    );
}
