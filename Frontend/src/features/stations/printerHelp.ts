import type { TablePrinter } from '@/api/production.api';
import { guideCard, type GuideCardRef } from '@/features/guide/guide';

/**
 * «ПГ-5b»: which card of «Допомога за столом» a printer that will not print
 * opens. A silent or never-heard PC is the button on the PC; a PC that does
 * not see its printer is the cable; everything else is not mended at the table.
 */
export function printerHelp(printer: TablePrinter): GuideCardRef {
    if (printer.state === 'agent_no_device') return guideCard('printer-unseen');
    // A PC removed from the system is also `agent_offline`; only its line tells.
    if (printer.state === 'agent_offline' && !(printer.short ?? '').includes('прибрано')) {
        return guideCard('printer-pc-off');
    }
    return guideCard('printer-setup');
}
