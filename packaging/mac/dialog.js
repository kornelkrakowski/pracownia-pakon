// JavaScript for Automation, invoked by /usr/bin/osascript on macOS.
function run(argv) {
    const app = Application.currentApplication();
    app.includeStandardAdditions = true;
    const kind = argv[0];
    try {
        if (kind === 'images') {
            const paths = app.chooseFile({ withPrompt: 'Otwórz skany', multipleSelectionsAllowed: true });
            return JSON.stringify(paths.map(path => path.toString()));
        }
        if (kind === 'directory') {
            return JSON.stringify([app.chooseFolder({ withPrompt: 'Wybierz folder' }).toString()]);
        }
        if (kind === 'project-save') {
            const path = app.chooseFileName({ withPrompt: 'Zapisz projekt', defaultName: 'Rolka.pakon' });
            return JSON.stringify([path.toString()]);
        }
        const prompts = { 'project-open': 'Otwórz projekt', ir: 'Wybierz skan w podczerwieni', flat: 'Wybierz klatkę referencyjną' };
        if (!Object.prototype.hasOwnProperty.call(prompts, kind)) {
            throw Error('Nieznany rodzaj okna.');
        }
        return JSON.stringify([app.chooseFile({ withPrompt: prompts[kind] }).toString()]);
    } catch (error) {
        if (error.errorNumber === -128) return '[]';
        throw error;
    }
}
