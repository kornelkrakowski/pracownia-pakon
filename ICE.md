# Digital ICE i podczerwień

Skaner może odczytać dodatkowy obraz w podczerwieni (IR), w którym widoczne są drobiny kurzu i część rys. Sposób wykorzystania tego kanału zależy od połączenia, trybu zapisu i materiału filmowego.

## Wybierz film i tryb zapisu

| Materiał | Ustawienie |
| --- | --- |
| Kolorowy negatyw C‑41 | Wybierz C‑41. Do oceny działania włącz korekcję i porównaj wynik z wersją bez korekcji. |
| Tradycyjny czarno-biały film srebrowy | Wybierz zwykły tryb czarno-biały. Srebro pochłania podczerwień w miejscach tworzących właściwy obraz, dlatego Pracownia wyłącza korekcję IR dla tego procesu. |
| Czarno-biały film chromogeniczny wywołany w C‑41 | Wybierz osobny tryb czarno-biały C‑41. Umożliwia on zlecenie korekcji, jeśli jest dostępna na danym stanowisku. |
| Slajd | Obsługa slajdów zależy od modelu i oprogramowania. Oceń szczegóły w jasnych partiach. Dla Kodachrome wykonaj osobną próbę na reprezentatywnej klatce. |

### Windows lub Mac połączony z hostem Windows

- **Bezpośredni TLX, obraz wywołany przez Pakon.** Pracownia prosi o odczyt z Digital ICE i zastosowanie dostępnej korekcji przy zapisie obrazu sRGB 8 bitów na kanał.
- **Bezpośredni TLX, liniowy TIFF 16-bitowy.** Włączenie opcji zleca pobranie kanału IR. Obraz RGB pozostaje liniowy. Jeśli sterownik zwróci czwarty kanał, obok RGB powstanie plik `.ir.tif`. Możesz wykorzystać go w Ciemni.
- **Oryginalny TLXClientDemo.** W trybie uruchamianym przez Pracownię opcje odczytu i zapisu proszą klienta producenta o korekcję obrazu wywołanego. Przy odbiorze wcześniej zeskanowanego bufora sposób jego pozyskania zależy od ustawień użytych w oryginalnym panelu.

### OpenPakon lub import z pliku

Pracownia sprawdza dostępność IR zgłoszoną przez OpenPakon i może zlecić usłudze korekcję przy zapisie klatki. Dotyczy to zarówno obrazu wywołanego, jak i liniowego TIFF z tej usługi. Wybór algorytmu należy do OpenPakon. [Kod źródłowy OpenPakon](https://github.com/jorshhh/open-pakon)

Przy imporcie obrazu RGB z osobnym, dopasowanym kanałem IR wczytaj referencję w Ciemni i ustaw siłę korekcji pyłu. Zdjęcie RGB z innej aplikacji może już zawierać korekcję wykonaną wcześniej.

## Jak ocenić wynik

Porównaj tę samą klatkę przy identycznej rozdzielczości i tych samych ustawieniach koloru. W powiększeniu 100% sprawdź drobinę pyłu, sąsiednie ziarno oraz drobne szczegóły w światłach i na krawędziach. Mając jeden odczyt RGB i IR, możesz wyeksportować z Ciemni dwa warianty z różnymi ustawieniami.

Metadane klatki rozróżniają zlecenie korekcji, obecność osobnego kanału IR i informację o IR zwróconą przez usługę. Komunikat o zleceniu Digital ICE oznacza, że polecenie zostało wysłane. Interfejs OEM nie potwierdza skuteczności czyszczenia pojedynczej klatki. [Podłączenie skanera i pierwsza rolka](HARDWARE.md)
