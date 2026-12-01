# Podłączenie skanera Pakon

| Skaner i połączenie | Co przygotować |
| --- | --- |
| F‑135 / F‑135 Plus, USB do Windows | Działająca instalacja Pakona z właściwym sterownikiem USB, firmware i modułem TLB. |
| F‑235 / F‑235 Plus / F‑235C, USB do Windows | Instalacja Pakona z modułem TLA. Do APS potrzebny jest odpowiedni podajnik. Opcja kasety APS dotyczy F‑235C z takim wyposażeniem. |
| F‑335 / F‑335C, USB do Windows | Instalacja Pakona z modułem TLC. |
| F‑135 / F‑135 Plus, USB do Maca | Lokalna usługa OpenPakon obsługująca ten skaner. |
| Mac i skaner przy komputerze Windows | Jedno z powyższych stanowisk Windows, host Pracowni i połączenie SSH między komputerami. |

Publiczny pakiet Pracowni dla Windows instaluje aplikację. Sterowniki USB, firmware, profile i składniki TLX pozyskujesz oddzielnie. Pracownia łączy się z lokalnym 32-bitowym serwerem TLX przez pomocniczy proces x86, korzystając z systemowego .NET Framework 4.x. Dostępne formaty i rozdzielczości zależą od modelu, wyposażenia i wersji oprogramowania skanera.

## Pierwsza rolka na Windows

1. Włącz skaner. W **Projekcie** wybierz rolkę, do której mają trafić klatki. Otwórz **Skaner** i pozostaw **Automatyczny wybór sterownika**.
2. Ustaw format taśmy, rodzaj filmu i rozdzielczość. Dla zwykłego kolorowego negatywu wybierz **C‑41**. Wyjście wywołane przez Pakon daje obraz sRGB 8 bitów na kanał. Wyjście liniowe zapisuje osobny TIFF 16-bitowy dla każdej klatki, do dalszej obróbki w Ciemni. [Wybór korekcji podczerwienią](ICE.md)
3. Rozpocznij skanowanie z pustym torem. Po komunikacie o gotowości podaj film zgodnie z instrukcją swojego modelu. Żółta kontrolka oznacza przygotowanie lub rozgrzewanie, zielona gotowość, niebieska pracę z rolką, czerwona błąd. Kliknięcie kontrolki otwiera monitor z opisem.
4. Po zapisie przejrzyj klatki na **Stykówce**. W folderze skanu znajdziesz obrazy oraz plik `Przebieg skanowania.txt`. Wybierz kolejną rolkę, gdy będziesz gotowy na jej podanie.

Na F‑235 profil **16Base** dla pełnej klatki 35 mm daje 3000 × 2000 pikseli, czyli natywne 6 MP bez interpolacji.

Jeśli ostatni odczyt trzeba powtórzyć, poczekaj na zakończenie zapisu i wybierz **Cofnij ostatni skan**. Okno potwierdzenia podaje rolkę i liczbę klatek z ostatniego przebiegu w projekcie. Po cofnięciu rolka jest nadal dostępna do kolejnego odczytu. Jej oryginalne obrazy pozostają w katalogu skanu.

Tryb automatyczny uruchamia skan bezpośrednio przez TLX. Jeżeli inny program zajmuje skaner, dokończ w nim pracę z poprzednią rolką i zamknij go. Jeśli TLXClientDemo ma klatki czekające na zapis, w Pracowni wybierz rolkę docelową i **Importuj klatki z bufora**. To polecenie odbiera poprzednią grupę. Ręczne otwarcie oryginalnego panelu jest dostępne w opcjach serwisowych.

### Podział klatek i numeracja

Transport filmu oraz granice klatek wyznacza sterownik. Planowana liczba pozycji na rolce służy do ewidencji. Możesz wskazać początek na stykówce poleceniem **Ustaw jako pierwsze zdjęcie**. Gdy sterownik podzieli fizyczną rolkę na dwa odcinki, wybierz tę samą rolkę i użyj polecenia **Skanuj dalszy odcinek**.

Podczas skanowania przez TLX pliki robocze otrzymują kolejne nazwy, np. `n001.tif`, `n002.tif`. Przy eksporcie numeracja DX korzysta z czytelnego oznaczenia na krawędzi. Przy braku odczytu program przypisuje nazwę na podstawie pozycji w całej rolce, np. `n07.tif` dla siódmej klatki. Ta sama nazwa obowiązuje przy eksporcie pojedynczej klatki.

## Mac ze skanerem przy Windows

1. Na PC uruchom **Skaner dla Maca (GitHub)** z menu Start albo `Skaner dla Maca.cmd` z pakietu przenośnego. Na PC musi działać serwer OpenSSH z kontem, do którego masz dostęp.
2. Na Macu otwórz `Skaner na PC.command` z paczki aplikacji. Podaj konto i adres komputera Windows. Przy pierwszym połączeniu porównaj odcisk klucza SSH ze znanym odciskiem komputera PC.
3. Pozostaw okna udostępniania i tunelu otwarte podczas pracy. Skany powstają na PC, a Pracownia kopiuje klatki i dostępne dane DX/IR na Maca. Po zakończeniu pracy zamknij połączenie.

## F‑135 lub F‑135 Plus bezpośrednio na Macu

Zainstaluj OpenPakon osobno i uruchom lokalną instancję usługi. Domyślne połączenie Pracowni to `127.0.0.1:8000`. Przy innym porcie ustaw `PAKON_OPENPAKON_PORT` przed otwarciem aplikacji. Adapter obsługuje taśmę 35 mm. Dla materiału ECN‑2 wybierz liniowy TIFF 16-bitowy i wywołanie w Ciemni. [Projekt OpenPakon](https://github.com/jorshhh/open-pakon)
