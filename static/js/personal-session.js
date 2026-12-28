/* Only personal/agenda caches; other modules' offline data is untouched. */
(function () {
    const script = document.currentScript;
    const user = script?.dataset.user || '';
    const prefix = 'organizador_horarios_data';
    function clearAgenda() {
        for (const key of Object.keys(localStorage)) {
            if (key.startsWith(prefix) || key === 'horarios_remote_workers_cleaned_v1') localStorage.removeItem(key);
        }
    }
    if (localStorage.getItem('personal_session_user') !== user || !user) clearAgenda();
    localStorage.setItem('personal_session_user', user);
    document.addEventListener('click', function (event) {
        if (event.target.closest('a.logout')) {
            clearAgenda();
            localStorage.removeItem('personal_session_user');
        }
    });
})();
