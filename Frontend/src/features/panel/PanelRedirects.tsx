import { Navigate, useLocation, useParams } from 'react-router-dom';

import { controlPanelTarget } from './panelLanding';

/** `/control-panel/*`: the address it used to be, sent on to «Панель». */
export function ControlPanelRedirect() {
    const params = useParams();
    const { search } = useLocation();
    return <Navigate to={controlPanelTarget(params['*'] ?? '', search)} replace />;
}
