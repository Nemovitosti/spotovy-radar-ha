# Spotový Radar pro Home Assistant

Ceny elektřiny v ČR, na Slovensku a v Polsku po čtvrthodinách: vyhlášené ceny OTE (OKTE, PSE) a predikce na
**72 hodin** s pásmem nejistoty. S tarifem nastaveným na [spotovyradar.cz](https://spotovyradar.cz) i koncová cena
(přirážka obchodníka, distribuce VT/NT, DPH).

Integrace potřebuje API klíč z tarifu **Smart Home**
([spotovyradar.cz/ucet/api](https://spotovyradar.cz/ucet/api)).

## Instalace

### HACS

1. Otevřete HACS a vyhledejte **Spotový Radar**.
2. Stáhněte integraci (**Download**) a restartujte Home Assistant.

Integrace je ve výchozím seznamu HACS, vlastní repozitář není potřeba přidávat.

### Ručně

Složku `custom_components/spotovy_radar` zkopírujte do `config/custom_components/` a restartujte
Home Assistant.

## Nastavení

**Nastavení → Zařízení a služby → Přidat integraci → Spotový Radar** a vložte klíč `sr_live_…`.
Klíč zůstane jen v Home Assistantu a posílá se jen v hlavičce `Authorization`. Když ho na webu
zrušíte, Home Assistant požádá o nový.

## Entity

| Entita | Popis |
|---|---|
| Cena elektřiny teď | Koncová cena běžící čtvrthodiny v Kč/kWh, u slovenského účtu v €/kWh (bez tarifu spot). Atribut `forecast` obsahuje celý výhled (`start`, `end`, `price`, `price_p10`, `price_p90`, `official`, `band`), `prices_30m` po půlhodinách (viz Baterie) |
| Spotová cena teď | Spot v Kč/kWh (€/kWh) bez DPH, atributy `spot_p10`, `spot_p90`, `spot_30m` |
| Cenové pásmo teď | `negative`, `cheap`, `normal`, `expensive` (semafor jako na webu) |
| Pravděpodobnost záporné ceny | % pro běžící čtvrthodinu |
| Začátek nejlevnějších 3 hodin | Souvislé okno v příštích 24 hodinách s nejnižší průměrnou cenou |
| Vydání predikce | Kdy vyšla použitá predikce (diagnostika) |
| Levná elektřina teď | Zapnuto v pásmu `cheap` nebo `negative` |
| Intenzita CO₂ teď | Jen účet CZ (od 0.3.0): odhad přímých emisí z výroby elektřiny v Česku v gCO2/kWh. Atribut `forecast` (`start`, `end`, `co2`) na 72 h |
| Začátek nejčistších 2 hodin | Jen účet CZ: souvislé okno v příštích 24 hodinách s nejnižší průměrnou intenzitou CO₂ |

**Slovensko** (od verze 0.2.0): účet založený na [spotovyradar.cz/sk](https://spotovyradar.cz/sk/)
dostává ceny OKTE v €/kWh na tři desetinná místa. Koncová cena je spot s přirážkou dodavatele
z účtu a DPH 23 %, distribuce zatím ne. Po změně trhu účtu integraci znovu načtěte (jednotka se
nastavuje při načtení).

**Polsko** (od verze 0.5.0): účet založený na [spotovyradar.cz/pl](https://spotovyradar.cz/pl/)
dostává ceny RCE (PSE) v zł/kWh na tři desetinná místa, převedené kurzem NBP. Koncová cena je
spot s marżą dodavatele z účtu a VAT 23 %, distribuce zatím ne. Integrace má polský překlad.

## Baterie: EMHASS a Smart Storage EMS (od 0.6.0)

Optimalizátory baterie nad [EMHASS](https://github.com/davidusb-geek/emhass) chtějí ceny jako
prostý seznam čísel po 30 minutách od běžící půlhodiny. Integrace je dává v atributech:

- `prices_30m` u **Ceny elektřiny teď**: koncová cena (bez tarifu spot), 96 hodnot = 48 h,
- `spot_30m` u **Spotové ceny teď**: spot bez DPH ve stejném tvaru.

Každá hodnota je průměr dvou čtvrthodin. Seznam končí tam, kde končí výhled, nic se nedomýšlí.
Na rozdíl od samotné vyhlášené ceny pokrývá i pozítří, takže optimalizátor nepočítá s kopií
dnešního dne.

V [Smart Storage EMS](https://github.com/jannowakk/ha-smart-storage-ems) (krok Prognózy a
tarify): nákupní tarif `custom`, entita ceny (v polské instalaci „Cena prądu teraz“) a atribut
`prices_30m`; výkup v režimu `sensor`, entita spotové ceny („Cena spotowa teraz“) a atribut
`spot_30m`. Jednotka je zł/kWh (Kč, €) jako u entity. Násobič DPH pro RCE se v režimu `sensor`
neuplatní, spot je bez DPH.

Data se stahují každých 5 minut, intenzita CO₂ jednou za hodinu (limit API je 240 dotazů za
hodinu na klíč). Když CO₂ chvíli nejde, ceny běží dál. Běžící čtvrthodina
se posouvá podle hodin, i když je API chvíli nedostupné.

## Příklad: bojler v levných čtvrthodinách

```yaml
automation:
  - alias: "Bojler podle Spotového Radaru"
    triggers:
      - trigger: state
        entity_id: binary_sensor.spotovy_radar_levna_elektrina_ted
    actions:
      - action: "switch.turn_{{ 'on' if trigger.to_state.state == 'on' else 'off' }}"
        target:
          entity_id: switch.bojler
```

Predikce je statistický odhad, ne garantovaná cena. Automatizace nastavte tak, aby výpadek API
nebo chybná predikce nic neohrozily.

## Akce (od 0.4.0)

Počítají z výhledu, který integrace už má, bez dalšího dotazu na API. Vrací odpověď
(`response_variable`). Bez dat skončí chybou, automatizace se pak zastaví a nic nezapne.

| Akce | Vstup | Odpověď |
|---|---|---|
| `spotovy_radar.find_window` | `hours`, `until` (čas dne „07:00“ nebo datum a čas), `after` | `found`, `start`, `end`, `minutes_until_start`, `average_price`, `unit` |
| `spotovy_radar.plan` | `hours`, nebo `kwh` + `power_kw` (+ `efficiency`), `until`, `after` | `feasible`, `intervals` (start, end), `active_now`, `average_price` |
| `spotovy_radar.days` | `window_hours` | `days` (průměr, nejlevnější a nejdražší okno každého dne) |

```yaml
- action: spotovy_radar.find_window
  data:
    hours: 2
    until: "07:00"
  response_variable: okno
- delay:
    minutes: "{{ okno.minutes_until_start }}"
```

## Blueprinty

Ve složce [`blueprints/automation/spotovy_radar`](blueprints/automation/spotovy_radar), import
jedním klikem na [spotovyradar.cz/dokumentace-api#automatizace](https://spotovyradar.cz/dokumentace-api#automatizace):

- **Spustit spotřebič do termínu:** myčka, pračka, nejlevnější souvislé okno do zvoleného času.
- **Nabít nebo nahřát do termínu:** auto, baterie, bojler, nejlevnější čtvrthodiny do termínu.
- **Kolik stojí zítřek a pozítří:** denní oznámení s průměrem a okny.
- **Spínač podle levné elektřiny:** zapnuto jen v levné elektřině, při výpadku vypnout.

Žádný blueprint při výpadku výhledu nic nezapne (kromě výslovně zapnuté záložní volby).

---

**English:** Czech, Slovak and Polish electricity prices (OTE, OKTE, PSE day-ahead) in 15-minute intervals plus a 72-hour
forecast from [spotovyradar.cz](https://spotovyradar.cz). Requires an API key (Smart Home plan).
Install from HACS (search for "Spotový Radar", no custom repository needed), restart Home Assistant, then add the integration in Settings → Devices & services.

## Vývoj

Testy běží proti skutečnému jádru Home Assistantu s napodobeným API
(`pytest-homeassistant-custom-component`, Python 3.14):

```bash
uv venv && uv pip install -r requirements_test.txt
uv run --no-project pytest
```

GitHub Actions je spouští při každém pushi spolu s kontrolami hassfest a HACS.
