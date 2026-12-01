# Pracownia Pakon

[Instrukcja po polsku](#instrukcja-po-polsku) · [English guide](#english-guide)

## Instrukcja po polsku

Pracownia Pakon to niezależna aplikacja na Windows i macOS do skanowania filmu, przeglądania stykówek i opracowywania klatek. Jeden projekt może obejmować kilka rolek. Do pracy z gotowymi zdjęciami wystarczy sama aplikacja. Interfejs jest dostępny po polsku, angielsku, niemiecku, hiszpańsku, niderlandzku i francusku.

### Wybierz pakiet

Pobierz pakiet dla swojego komputera z [wydania v1.5.4](https://github.com/kornelkrakowski/pracownia-pakon/releases/tag/v1.5.4).

| System | Pakiet | Uruchomienie |
| --- | --- | --- |
| Windows 10 lub 11, x64 | `Pracownia-Pakon-1.5.4-Windows-x64.msi` | Zamknij poprzednią wersję Pracowni, uruchom MSI i wybierz **Pracownia Pakon (GitHub)** w menu Start. |
| Windows 10 lub 11, x64 | ZIP dla Windows | Rozpakuj cały folder i uruchom `Pracownia Pakon.exe`. |
| macOS 12 lub nowszy, procesor Apple | ZIP dla Apple Silicon | Rozpakuj archiwum w Finderze i przeciągnij aplikację do folderu Aplikacje. |
| macOS 12 lub nowszy, procesor Intel | ZIP dla Intel | Rozpakuj archiwum w Finderze i przeciągnij aplikację do folderu Aplikacje. |

Typ procesora na Macu sprawdzisz w menu Apple → **Ten Mac**. Oba pakiety macOS zawierają interpreter i biblioteki obrazu. Wydanie v1.5.4 nie ma podpisu Apple Developer ID ani notaryzacji.

MSI instaluje aplikację dla bieżącego konta Windows. Do jej uruchomienia potrzebny jest Microsoft Visual C++ Redistributable v14 x64.

Do skanowania po USB na Windows potrzebna jest osobno przygotowana instalacja producenta z odpowiednim sterownikiem, firmware i bibliotekami TLX. Na Macu możesz pracować ze skanerem przy komputerze Windows lub połączyć się lokalnie z F‑135/F‑135 Plus przez OpenPakon. [Instrukcja podłączenia i pierwszego skanu](HARDWARE.md)

### Od rolki do plików

1. W widoku **Projekt** nazwij projekt, dodaj rolki i zapisz plik `.pakon`. Po wybraniu rolki kliknij **Importuj…**, aby wczytać gotowe klatki lub pasek filmu. Jeśli masz podłączony skaner, przejdź do **Skanera**.
   W zakładce **Skaner** wybierz **Skanuj nową rolkę**, aby utworzyć osobną rolkę w tym projekcie i zacząć jej skan z bieżącymi ustawieniami. **Skanuj dalszy odcinek** dopisuje klatki do wybranej rolki.
2. Na **Stykówce** przejrzyj jedną rolkę albo cały projekt. Oznacz klatki klawiszami **P** (wybrana), **X** (odrzucona) i **U** (bez oceny). Możesz filtrować widok i eksportować zaznaczenie z kilku rolek.
3. Otwórz klatkę w **Ciemni**. Sprawdź histogram, ustaw kadr i obrót, skoryguj ekspozycję oraz kolor. Dla źródła z pasującym kanałem podczerwieni dostępna jest korekcja pyłu. [Digital ICE i praca z podczerwienią](ICE.md)
4. Wybierz **Eksportuj…** i folder docelowy. Pracownia zapisuje RGB TIFF 16-bitowy lub JPEG 8-bitowy. Pasek u dołu okna pokazuje liczbę przygotowanych klatek i ich łączną liczbę. Zakończenie eksportu oznacza, że pliki trafiły do folderu docelowego. Eksport całego projektu tworzy oddzielny folder dla każdej niepustej rolki.

Jeśli chcesz powtórzyć ostatni przebieg, w zakładce **Skaner** wybierz **Cofnij ostatni skan**. Przed potwierdzeniem sprawdź nazwę rolki i liczbę klatek. Pracownia odpina z projektu klatki z tego przebiegu, również wtedy, gdy był to kolejny odcinek tej samej rolki. Oryginały pozostają w folderze skanu. Możesz ponownie wybrać rolkę i rozpocząć odczyt.

Plik `.pakon` przechowuje kolejność klatek, oceny, kadry, korekty i odwołania do obrazów. Tworząc kopię projektu, zachowaj także oryginalne skany i pliki referencyjne wraz z ich układem folderów.

### Lampa między rolkami (F‑235)

W zakładce **Skaner → Ustawienia zaawansowane** możesz włączyć **Podtrzymuj rozgrzanie między rolkami**. Po zapisaniu klatek Pracownia prosi sterownik TLX o ustawienie lampy na poziom roboczy. Przy krótkiej przerwie kolejna rolka może być gotowa szybciej. Po trzech minutach bez kolejnego skanu aplikacja prosi o przyciemnienie lampy. Możesz zakończyć sesję wcześniej. Dłuższa praca lampy może skrócić żywotność żarówki.

Opcja jest domyślnie wyłączona. Dotyczy rodziny F‑235 połączonej przez TLX na Windows, także przy pracy z Maca przez zaktualizowane stanowisko Windows. Skaner nadal sam sprawdza gotowość przed przyjęciem filmu. Według instrukcji Pakona prowadnica pozostaje otwarta dla filmu 35 mm i zwęża się dla APS. Z wyjęciem filmu poczekaj do zatrzymania silnika. [Instrukcja F‑235 producenta, str. 2, 10 i 12](https://manuals.plus/m/f715f55efcaf68ae07fdab949880941ce1bf9746eb699f546151f5862e59b7e4)

### Uruchomienie ze źródeł

Użyj Pythona 3.12 z Tk. W katalogu projektu utwórz i aktywuj środowisko wirtualne, a następnie zainstaluj zależności i otwórz aplikację.

```sh
python -m pip install -r requirements.txt
python app.py
```

Testy aplikacji uruchamia `python -m unittest discover -s tests -v`.

### Budowanie publicznych pakietów

Do kompilacji dla Windows użyj 64-bitowego Pythona 3.12.10 i zależności z `packaging/public/requirements-build.txt`. W aktywnym środowisku wykonaj kolejno:

```powershell
python -m pip install -r packaging/public/requirements-build.txt
python packaging/public/build_release.py windows --components dist
python packaging/windows/build_public_msi.py --exe "dist/Pracownia Pakon.exe" --notices "dist/THIRD-PARTY-NOTICES.txt"
```

Warianty macOS zbudujesz poleceniem `python packaging/public/build_release.py mac`. Skrypt korzysta z przypiętych archiwów środowiska uruchomieniowego i bibliotek, weryfikuje ich sumy SHA-256 i tworzy osobny ZIP dla każdej architektury. Wyniki buildów trafiają do `dist`.

### Licencja

Pracownia Pakon jest dostępna na licencji MIT. Możesz używać programu prywatnie i komercyjnie, modyfikować go oraz udostępniać własne wersje. Dołącz informację o prawach autorskich i treść licencji do rozpowszechnianych kopii. [Pełna treść licencji MIT](LICENSE)

Biblioteki dołączone do pakietów mają własne licencje opisane w dołączonych notach. Sterowniki, firmware i oprogramowanie producenta skanera podlegają osobnym warunkom producenta.

## English guide

Pracownia Pakon is an independent desktop application for Windows and macOS. You can scan film, review contact sheets, and edit frames from several rolls in one project. To work with existing scans, all you need is the application. The interface is available in Polish, English, German, Spanish, Dutch, and French.

### Choose a package

Download the package for your computer from the [v1.5.4 release](https://github.com/kornelkrakowski/pracownia-pakon/releases/tag/v1.5.4).

| System | Package | How to get started |
| --- | --- | --- |
| Windows 10 or 11, x64 | `Pracownia-Pakon-1.5.4-Windows-x64.msi` | Close any previous version of the app, run the MSI, and open **Pracownia Pakon (GitHub)** from the Start menu. |
| Windows 10 or 11, x64 | Windows ZIP | Extract the entire folder and run `Pracownia Pakon.exe`. |
| macOS 12 or later, Apple silicon | Apple silicon ZIP | Extract the archive in Finder and drag the app into Applications. |
| macOS 12 or later, Intel | Intel ZIP | Extract the archive in Finder and drag the app into Applications. |

To check which processor your Mac has, open the Apple menu and choose **About This Mac**. Both macOS packages include the Python interpreter and imaging libraries. The v1.5.4 macOS packages are unsigned and have not been notarized by Apple.

The MSI installs the app for the current Windows user. Running it requires the Microsoft Visual C++ v14 Redistributable (x64).

To scan over USB on Windows, install the manufacturer's driver, firmware, and TLX libraries separately. On a Mac, you can use a scanner connected to a Windows computer or connect an F‑135 or F‑135 Plus directly using OpenPakon. [Scanner setup and first scan (in Polish)](HARDWARE.md)

### From film roll to exported images

1. In **Project**, name your project, add rolls, and save the `.pakon` file. Select a roll and click **Import…** to load existing frames or a film strip. To use a connected scanner, open **Scanner**. Choose **Scan new roll** to create a roll in the current project and start scanning with the current settings. Choose **Scan next section** to append frames to the selected roll.
2. In **Contact sheet**, review one roll or the whole project. Press **P** to pick a frame, **X** to reject it, or **U** to clear its rating. You can filter the view and export a selection spanning several rolls.
3. Open a frame in **Darkroom**. Check the histogram, crop or rotate the frame, and adjust exposure and colour. Dust correction is available for scans with a matching infrared channel. [Digital ICE and infrared processing (in Polish)](ICE.md)
4. Choose **Export…** and select the destination folder. The app writes 16-bit RGB TIFF or 8-bit JPEG files. The progress bar at the bottom of the window shows how many frames have been prepared out of the total. The export finishes when the files are in the destination folder. When you export an entire project, each non-empty roll gets its own folder.

To repeat the most recent scan, open **Scanner** and choose **Undo last scan**. Check the roll name and frame count before confirming. The app removes the frames from that scan from the project, even when they were added to an existing roll. The original files stay in the scan folder. Select the roll again when you're ready to rescan.

The `.pakon` file stores frame order, ratings, crops, adjustments, and links to the images. When backing up a project, copy the original scans and reference files too, keeping their folder structure intact.

### Lamp between rolls (F‑235)

In **Scanner → Advanced settings**, you can enable **Keep scanner warm between rolls**. After saving the frames, the app asks the TLX driver to set the lamp to its scanning level. This may shorten the wait for the next roll after a brief pause. After three minutes without another scan, the app asks the driver to dim the lamp. You can end the session sooner. Keeping the lamp on for longer may shorten the life of the bulb.

This setting is off by default. It applies to the F‑235 family connected through TLX on Windows, including when you scan from a Mac through an updated Windows scanner host. The scanner still checks that it is ready before accepting film. According to Pakon's manual, the film gate stays open for 35 mm and narrows for APS. Wait for the motor to stop before removing film. [Pakon F‑235 user manual, pp. 2, 10 and 12](https://manuals.plus/m/f715f55efcaf68ae07fdab949880941ce1bf9746eb699f546151f5862e59b7e4)

### Run from source

Use Python 3.12 with Tk. Create and activate a virtual environment in the project directory, then install the dependencies and start the app.

```sh
python -m pip install -r requirements.txt
python app.py
```

Run the application tests with `python -m unittest discover -s tests -v`.

### Build the public packages

For Windows, use 64-bit Python 3.12.10 and the dependencies listed in `packaging/public/requirements-build.txt`. Run these commands in order with the virtual environment active.

```powershell
python -m pip install -r packaging/public/requirements-build.txt
python packaging/public/build_release.py windows --components dist
python packaging/windows/build_public_msi.py --exe "dist/Pracownia Pakon.exe" --notices "dist/THIRD-PARTY-NOTICES.txt"
```

To build the macOS packages, run `python packaging/public/build_release.py mac`. The script uses pinned runtime and library archives, verifies their SHA-256 checksums, and creates a separate ZIP for each architecture. Build output goes into `dist`.

### License

Pracownia Pakon is available under the MIT License. You can use it privately or commercially, modify it, and distribute your own versions. Include the copyright notice and license text with any copies you distribute. [Full MIT License](LICENSE)

Bundled libraries have their own licenses, listed in the notices included with the packages. The scanner manufacturer's drivers, firmware, and software are subject to the manufacturer's separate terms.
