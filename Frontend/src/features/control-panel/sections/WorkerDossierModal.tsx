import WorkerDossier, {
    type WorkerDossierProps,
} from '@/features/control-panel/sections/WorkerDossier';

/**
 * The dossier over a full-screen dim — the roster's door on «Огляд».
 *
 * A thin shell since «Р-27» pass 3: the body is `WorkerDossier`, which the
 * person page (`/panel/people/:id`) draws without a dialog. Kept while the
 * roster still opens it; every rule lives in `useWorkerDossier`.
 */
export default function WorkerDossierModal(props: Omit<WorkerDossierProps, 'frame'>) {
    return <WorkerDossier {...props} frame="modal" />;
}
