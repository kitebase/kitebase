from kitebase.i18n import register_translations

register_translations('it', {
    # db endpoint — CRUD
    'Table name is required':           'Nome tabella obbligatorio',
    "Table '{name}' not found":         "Tabella '{name}' non trovata",
    "Unsupported method: '{method}'":   "Metodo non supportato: '{method}'",
    'Record with id {id} not found':    'Record con id {id} non trovato',
    'The row is not in this list any more: nothing was done. Reload the list and try again':
        'La riga non è più in questa lista: non è stato fatto niente. Ricarica la lista e riprova',
    '{n} of the {total} rows are not in this list any more: nothing was done. Reload the list and try again':
        '{n} delle {total} righe non sono più in questa lista: non è stato fatto niente. Ricarica la lista e riprova',
    "db get reads one record, by '{field}': lists are read with the endpoint 'query'":
        "db get legge un record, per '{field}': le liste si leggono con l'endpoint 'query'",
    # references to a record of any table (kitebase.refs)
    'No {model} {id}':                  '{model} {id} non trovato',
    'No data provided for creation':    'Nessun dato fornito per la creazione',
    'Record created successfully':      'Record creato con successo',
    'Record ID is required for updates':'ID record obbligatorio per l\'aggiornamento',
    'No data provided for update':      'Nessun dato fornito per l\'aggiornamento',
    'Some values are not valid':        'Alcuni valori non sono validi',
    'A value is required':              'Valore obbligatorio',
    'Not a valid email address':        'Non è un indirizzo email valido',
    # RefSet fields (kitebase.refsets)
    'A list is expected':               'È attesa una lista',
    'Not found: {keys}':                'Non trovati: {keys}',
    '{fields} can be read in the records format only': '{fields} si legge solo nel formato records',
    'Record updated successfully':      'Record aggiornato con successo',
    'Record ID is required for deletion':'ID record obbligatorio per l\'eliminazione',
    'Record deleted successfully':      'Record eliminato con successo',
    '{table} «{name}»: it cannot be deleted, it is used by {users}':
        '{table} «{name}»: non si può cancellare, è usato da {users}',
    'Query not defined':                'Query non definita',
    "Unknown format '{format}': one of {formats}": "Formato '{format}' sconosciuto: uno fra {formats}",

    # duplicate (kitebase.duplicate)
    'Duplicate':                        'Duplica',
    'Duplicate {label}?':               'Duplicare {label}?',
    'Duplicate of {label}':             'Copia di {label}',
    'No record {id}':                   'Nessun record {id}',

    # export
    'Export':                           'Esporta',
    '{n} rows':                         '{n} righe',
    '1 row':                            '1 riga',
    'No rows to export':                'Nessuna riga da esportare',
    'No columns to export':             'Nessuna colonna da esportare',
    '{n} rows are more than the {limit} an export can hold: narrow the selection':
        "{n} righe sono più delle {limit} che un'esportazione può contenere: restringi la selezione",
    "Unknown export format: '{format}'": "Formato di esportazione sconosciuto: '{format}'",
    'Text, tab separated (.txt)':       'Testo separato da tabulazioni (.txt)',

    # auth
    'Username and password are required': 'Username e password obbligatori',
    'Invalid credentials':              'Credenziali non valide',
    'Account is inactive':              'Account non attivo',
    'User not authenticated':           'Utente non autenticato',

    # the guide (help.py)
    'Contents':                         'Indice',
    'Commands':                         'Comandi',
    'Fields':                           'Campi',
    'See also':                         'Vedi anche',
    'What it is for':                   'A cosa serve',
    'Inside the form':                  'Dentro la scheda',
    'When you select a row':            'Quando selezioni una riga',
    'Beside the list':                  'Accanto alla lista',
    'Filling in the fields':            'Come si compilano i campi',
    'Choosing from another table':      "Scegliere da un'altra tabella",
    'Type to search and pick with the arrow keys and Enter. '
    '*Search more...*, at the end of the list, opens the whole table.':
        'Scrivi per cercare e scegli con le frecce e Invio. '
        "*Cerca altro...*, in fondo all'elenco, apre tutta la tabella.",
    'Dates':                            'Date',
    'Type the date, or pick it from the calendar.':
        'Scrivi la data, o sceglila dal calendario.',
    'up to {size} MB':                  'fino a {size} MB',
    'Manual':                           'Manuale',
    'version':                          'versione',
    'See':                              'Vedi',
    'Other pages':                      'Altre pagine',

    # The periods of a filter (kitebase.presets)
    'Today':                            'Oggi',
    'Yesterday':                        'Ieri',
    'This week':                        'Questa settimana',
    'Last week':                        'Settimana scorsa',
    'This month':                       'Questo mese',
    'Last month':                       'Mese scorso',
    'This year':                        "Quest'anno",
    'Last year':                        'Anno scorso',
    'Any date':                         'Tutte le date',
})
