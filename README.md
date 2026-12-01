# Pracownia Pakon

Pracownia Pakon to niezależna aplikacja na Windows i macOS do skanowania filmu, przeglądania stykówek i opracowywania klatek. Jeden projekt może obejmować kilka rolek. Do pracy z gotowymi zdjęciami wystarczy sama aplikacja. Interfejs jest dostępny po polsku, angielsku, niemiecku, hiszpańsku, niderlandzku i francusku.

## Wybierz pakiet

Pobierz pakiet dla swojego komputera z [wydania v1.5.3](https://github.com/kornelkrakowski/pracownia-pakon/releases/tag/v1.5.3).

| System | Pakiet | Uruchomienie |
| --- | --- | --- |
| Windows 10 lub 11, x64 | `Pracownia-Pakon-1.5.3-Windows-x64.msi` | Zamknij poprzednią wersję Pracowni, uruchom MSI i wybierz **Pracownia Pakon (GitHub)** w menu Start. |
| Windows 10 lub 11, x64 | ZIP dla Windows | Rozpakuj cały folder i uruchom `Pracownia Pakon.exe`. |
| macOS 12 lub nowszy, procesor Apple | ZIP dla Apple Silicon | Rozpakuj archiwum w Finderze i przeciągnij aplikację do folderu Aplikacje. |
| macOS 12 lub nowszy, procesor Intel | ZIP dla Intel | Rozpakuj archiwum w Finderze i przeciągnij aplikację do folderu Aplikacje. |

Typ procesora na Macu sprawdzisz w menu Apple → **Ten Mac**. Oba pakiety macOS zawierają interpreter i biblioteki obrazu. Wydanie v1.5.3 nie ma podpisu Apple Developer ID ani notaryzacji.

MSI instaluje aplikację dla bieżącego konta Windows. Do jej uruchomienia potrzebny jest Microsoft Visual C++ Redistributable v14 x64.

Do skanowania po USB na Windows potrzebna jest osobno przygotowana instalacja producenta z odpowiednim sterownikiem, firmware i bibliotekami TLX. Na Macu możesz pracować ze skanerem przy komputerze Windows lub połączyć się lokalnie z F‑135/F‑135 Plus przez OpenPakon. [Instrukcja podłączenia i pierwszego skanu](HARDWARE.md)

## Od rolki do plików

1. W widoku **Projekt** nazwij projekt, dodaj rolki i zapisz plik `.pakon`. Po wybraniu rolki kliknij **Importuj**, aby wczytać gotowe klatki lub pasek filmu. Jeśli masz podłączony skaner, przejdź do **Skanera**.
   W zakładce **Skaner** wybierz **Skanuj nową rolkę**, aby utworzyć osobną rolkę w tym projekcie i zacząć jej skan z bieżącymi ustawieniami. **Skanuj dalszy odcinek** dopisuje klatki do wybranej rolki.
2. Na **Stykówce** przejrzyj jedną rolkę albo cały projekt. Oznacz klatki klawiszami **P** (wybrana), **X** (odrzucona) i **U** (bez oceny). Możesz filtrować widok i eksportować zaznaczenie z kilku rolek.
3. Otwórz klatkę w **Ciemni**. Sprawdź histogram, ustaw kadr i obrót, skoryguj ekspozycję oraz kolor. Dla źródła z pasującym kanałem podczerwieni dostępna jest korekcja pyłu. [Digital ICE i praca z podczerwienią](ICE.md)
4. Wybierz **Eksportuj** i folder docelowy. Pracownia zapisuje RGB TIFF 16-bitowy lub JPEG 8-bitowy. Eksport całego projektu tworzy oddzielny folder dla każdej niepustej rolki.

Jeśli chcesz powtórzyć ostatni przebieg, w zakładce **Skaner** wybierz **Cofnij ostatni skan**. Przed potwierdzeniem sprawdź nazwę rolki i liczbę klatek. Pracownia odpina z projektu klatki z tego przebiegu, również wtedy, gdy był to kolejny odcinek tej samej rolki. Oryginały pozostają w folderze skanu. Możesz ponownie wybrać rolkę i rozpocząć odczyt.

Plik `.pakon` przechowuje kolejność klatek, oceny, kadry, korekty i odwołania do obrazów. Tworząc kopię projektu, zachowaj także oryginalne skany i pliki referencyjne wraz z ich układem folderów.

## Uruchomienie ze źródeł

Użyj Pythona 3.12 z Tk. W katalogu projektu utwórz i aktywuj środowisko wirtualne, a następnie zainstaluj zależności i otwórz aplikację.

```sh
python -m pip install -r requirements.txt
python app.py
```

Testy aplikacji uruchamia `python -m unittest discover -s tests -v`.

## Budowanie publicznych pakietów

Do kompilacji dla Windows użyj 64-bitowego Pythona 3.12.10 i zależności z `packaging/public/requirements-build.txt`. W aktywnym środowisku wykonaj kolejno:

```powershell
python -m pip install -r packaging/public/requirements-build.txt
python packaging/public/build_release.py windows --components dist
python packaging/windows/build_public_msi.py --exe "dist/Pracownia Pakon.exe" --notices "dist/THIRD-PARTY-NOTICES.txt"
```

Warianty macOS zbudujesz poleceniem `python packaging/public/build_release.py mac`. Skrypt korzysta z przypiętych archiwów środowiska uruchomieniowego i bibliotek, weryfikuje ich sumy SHA-256 i tworzy osobny ZIP dla każdej architektury. Wyniki buildów trafiają do `dist`.

## Licencja

Pracownia Pakon jest dostępna na licencji MIT. Możesz używać programu prywatnie i komercyjnie, modyfikować go oraz udostępniać własne wersje. Dołącz informację o prawach autorskich i treść licencji do rozpowszechnianych kopii. [Pełna treść licencji MIT](LICENSE)

Biblioteki dołączone do pakietów mają własne licencje opisane w dołączonych notach. Sterowniki, firmware i oprogramowanie producenta skanera podlegają osobnym warunkom producenta.
