// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
export const SOURCE_SPANISH: Readonly<Record<string, string>> = {
  'This workspace needs an embedding model for documents before synchronization can start.':
    'Este espacio de trabajo necesita un modelo de embeddings para documentos antes de iniciar la sincronización.',
  'This workspace needs an embedding model for tables before synchronization can start.':
    'Este espacio de trabajo necesita un modelo de embeddings para tablas antes de iniciar la sincronización.',
  'This workspace needs embedding models for documents and tables before synchronization can start.':
    'Este espacio de trabajo necesita modelos de embeddings para documentos y tablas antes de iniciar la sincronización.',
  'In Model assignments, choose the destination workspace and assign the missing models.':
    'En Asignación de modelos, elige el espacio de trabajo de destino y asigna los modelos que faltan.',
  'Ask an administrator to set up model assignments for the destination workspace.':
    'Pide a un administrador que configure las asignaciones de modelos para el espacio de trabajo de destino.',
  'Open model assignments': 'Abrir asignación de modelos',
  'Verify existing imports': 'Verificar importaciones anteriores',
  'Existing imports': 'Importaciones anteriores',
  'The synchronization stays paused while Koinon checks files it previously imported.':
    'La sincronización seguirá en pausa mientras Koinon comprueba los archivos que ya importó.',
  'Finding existing imports…': 'Buscando importaciones anteriores…',
  'Verifying existing imports…': 'Verificando importaciones anteriores…',
  'Imports verified': 'Importaciones verificadas',
  'Last verification update': 'Última actualización de la verificación',
  'Verification by file': 'Verificación por archivo',
  'Show file status': 'Consultar el estado de los archivos',
  'Next page of files': 'Página siguiente de archivos',
  'File reference': 'Referencia del archivo',
  'File details unavailable': 'Detalles del archivo no disponibles',
  'No files on this page.': 'No hay archivos en esta página.',
  'Waiting to verify': 'Pendiente de verificación',
  'Checking file': 'Comprobando el archivo',
  'Waiting to retry': 'Pendiente de reintento',
  Verified: 'Verificado',
  Stopped: 'Detenido',
  'Access required': 'Se requiere acceso',
  'Needs review': 'Requiere revisión',
  Expired: 'Caducado',
  Canceled: 'Cancelado',
  'Status unavailable': 'Estado no disponible',
  'Imports needing attention': 'Importaciones que requieren atención',
  'Check verification': 'Consultar verificación',
  'Retry verification request': 'Reintentar la solicitud de verificación',
  'Verification start is unconfirmed. Retry the same request to continue.':
    'El inicio de la verificación está sin confirmar. Reintenta la misma solicitud para continuar.',
  'Back to synchronizations': 'Volver a las sincronizaciones',
  'Cancel verification': 'Cancelar verificación',
  'Renew verification': 'Renovar verificación',
  'Prepare folder again': 'Volver a preparar la carpeta',
  'Verification complete. Review the proposed changes.':
    'Verificación completada. Revisa los cambios propuestos.',
  'The existing imports have changed or need attention. Check the imported files before preparing again.':
    'Las importaciones anteriores han cambiado o requieren atención. Revisa los archivos importados antes de volver a preparar la carpeta.',
  'Access to existing imports is required. Restore access before preparing again.':
    'Se necesita acceso a las importaciones anteriores. Recupera el acceso antes de volver a preparar la carpeta.',
  'Cancel verification of existing imports? The synchronization will stay paused.':
    '¿Quieres cancelar la verificación de las importaciones anteriores? La sincronización seguirá en pausa.',
  'Verification canceled. The synchronization is paused.':
    'Verificación cancelada. La sincronización sigue en pausa.',
  'Verification expired. Prepare the folder again.':
    'La verificación ha caducado. Vuelve a preparar la carpeta.',
  'Verification could not be confirmed. Check again before continuing.':
    'No se ha podido confirmar la verificación. Consulta su estado antes de continuar.',
  'Access to this verification could not be confirmed. Check your access and prepare the folder again.':
    'No se ha podido confirmar el acceso a esta verificación. Comprueba tus permisos y vuelve a preparar la carpeta.',
  'Review file processing': 'Revisar el procesamiento de archivos',
  'Some existing imports could not be verified. Keep this synchronization paused and ask your administrator to check the imported files.':
    'No se han podido verificar algunas importaciones anteriores. Mantén la sincronización en pausa y pide a tu administrador que revise los archivos importados.',
  'Review how documents and tables in this folder will be processed. The synchronization stays paused until you resume it.':
    'Revisa cómo se procesarán los documentos y las tablas de esta carpeta. La sincronización seguirá en pausa hasta que la reanudes.',
  'Apply changes and keep paused': 'Aplicar los cambios y mantener en pausa',
  'Processing updated. Resume the synchronization when you are ready.':
    'Procesamiento actualizado. Reanuda la sincronización cuando quieras.',
  'Review tables': 'Revisar tablas',
  'Review table changes': 'Revisar cambios en las tablas',
  'Choose which existing table each incoming table replaces, or add it as a new table. Existing tables keep their identity when retained.':
    'Elige qué tabla existente sustituye cada tabla entrante o añádela como tabla nueva. Las tablas conservadas mantienen su identidad.',
  'Some tables cannot be distinguished safely. Ask your administrator to check the table details before continuing.':
    'Algunas tablas no se pueden distinguir con seguridad. Pide a tu administrador que revise sus detalles antes de continuar.',
  'Incoming tables': 'Tablas entrantes',
  'Whole file': 'Archivo completo',
  'Data path': 'Ruta de datos',
  Worksheet: 'Hoja',
  'Header row': 'Fila de encabezado',
  'Data starts at row': 'Los datos empiezan en la fila',
  'Table details unavailable': 'Detalles de la tabla no disponibles',
  'Use existing table or add new': 'Usar tabla existente o añadir una nueva',
  'Choose a table': 'Elige una tabla',
  'Add as a new table': 'Añadir como tabla nueva',
  'Tables to retire': 'Tablas que se retirarán',
  'Confirm each table to remove from this imported dataset. Original files stay unchanged.':
    'Confirma cada tabla que se eliminará de este conjunto de datos importado. Los archivos originales no se modifican.',
  'Remove table': 'Eliminar tabla',
  'Tables retained': 'Tablas conservadas',
  'Tables added': 'Tablas añadidas',
  'Tables removed': 'Tablas eliminadas',
  'Continue checks this file again. You will review and approve the folder rules before any table is replaced.':
    'Continuar comprueba este archivo de nuevo. Revisarás y aprobarás las reglas de la carpeta antes de sustituir ninguna tabla.',
  'Continue to policy review': 'Continuar a la revisión de reglas',
  'Cancel table review': 'Cancelar revisión de tablas',
  'Table details changed. Review the file again.':
    'Los detalles de las tablas han cambiado. Revisa el archivo de nuevo.',
  'File being reviewed': 'Archivo en revisión',
  'Table changes in this approval': 'Cambios de tablas en esta aprobación',
  'Settings you are approving': 'Configuración que vas a aprobar',
  'Existing synchronization keeps its original source and processing mode.':
    'La sincronización existente conserva su origen y modo de procesamiento originales.',
  'The file type changed. Automatic conversion is not supported.':
    'Ha cambiado el tipo de archivo. No se admite la conversión automática.',
  'Last complete source check': 'Última comprobación completa del origen',
  'Last successful synchronization': 'Última sincronización completada',
  'No complete source check recorded.': 'No consta ninguna comprobación completa del origen.',
  'No successful synchronization recorded.': 'No consta ninguna sincronización completada.',
  'No changes found': 'No se han encontrado cambios',
  'Changes applied': 'Cambios aplicados',
  'Folder synchronization': 'Sincronización de la carpeta',
  'Run status': 'Estado de la ejecución',
  'Source check history is unavailable.':
    'El historial de comprobaciones del origen no está disponible.',
  'This run ended before the source check finished.':
    'La ejecución terminó antes de completar la comprobación del origen.',
  'The next update is delayed. Previously imported files keep their existing access rules.':
    'La próxima actualización se ha retrasado. Los archivos ya importados mantienen sus reglas de acceso.',
  'Included in selection': 'Incluido en la selección',
  'Excluded by your rules': 'Excluido por tus reglas',
  'Request from the previous client was checked. Review the synchronization before starting new work.':
    'Se ha comprobado la solicitud del cliente anterior. Revisa la sincronización antes de iniciar un nuevo trabajo.',
  'Preparation from the previous client was checked. Review the synchronization before starting new work.':
    'Se ha comprobado la preparación del cliente anterior. Revisa la sincronización antes de iniciar un nuevo trabajo.',
  'You can review the files. Processing for this folder is temporarily unavailable.':
    'Puedes revisar los archivos. El procesamiento de esta carpeta no está disponible en este momento.',
  'Folder synchronization is not available. Contact your administrator.':
    'La sincronización de carpetas no está disponible. Contacta con tu administrador.',
  'Choose one source folder. Compatible files in that folder are synchronized together.':
    'Elige una carpeta de origen. Los archivos compatibles de esa carpeta se sincronizan juntos.',
  'Automatic processing by file type': 'Procesamiento automático según el tipo de archivo',
  'Legacy document synchronization': 'Sincronización anterior de documentos',
  'Legacy table synchronization': 'Sincronización anterior de tablas',
  'Reviewed synchronization': 'Sincronización revisada',
  'Source folder': 'Carpeta de origen',
  'Source file': 'Archivo de origen',
  'Imported copy': 'Copia importada',
  'Files in this update': 'Archivos de esta actualización',
  'Use this folder instead': 'Usar esta carpeta en su lugar',
  'Source folder changed. Review your exclusions.':
    'Ha cambiado la carpeta de origen. Revisa las exclusiones.',
  Tables: 'Tablas',
  'Return to synchronization': 'Volver a la sincronización',
  'Return to synchronization setup': 'Volver a configurar la sincronización',
  'Edit synchronization': 'Editar sincronización',
  'Current source': 'Origen actual',
  'Choose your source again. Your other settings have been kept.':
    'Elige de nuevo el origen. Se han conservado los demás ajustes.',
  'Cancel changes': 'Cancelar cambios',
  'Status could not be refreshed. Showing the last checked status.':
    'No se ha podido actualizar el estado. Se muestra la última comprobación.',
  'Status last checked': 'Última comprobación del estado',
  'Rules approved. Start a sync when you are ready.':
    'Reglas aprobadas. Inicia una sincronización cuando quieras.',
  'Start sync': 'Iniciar sincronización',
  'Next scheduled check': 'Próxima comprobación programada',
  'Next check is not available.': 'La próxima comprobación no está disponible.',
  'Reviewed schedule is unavailable.': 'La programación revisada no está disponible.',
  'Updates run only when you start a sync.':
    'Las actualizaciones solo se ejecutan cuando inicias una sincronización.',
  'No synchronizations yet.': 'Todavía no hay sincronizaciones.',
  'No runs on this page.': 'No hay ejecuciones en esta página.',
  'Time zone': 'Zona horaria',
  Finished: 'Finalizada',
  'Last status update': 'Última actualización de estado',
  Active: 'Activa',
  Paused: 'Pausada',
  'Awaiting approval': 'Pendiente de aprobación',
  'Processing settings': 'Configuración de procesamiento',
  'Uses this installation’s processing settings. Your administrator manages extraction, models, and indexing.':
    'Utiliza la configuración de procesamiento de esta instalación. Tu administrador gestiona la extracción, los modelos y la indexación.',
  'Extract text and prepare documents for search.':
    'Extraer texto y preparar documentos para las búsquedas.',
  'Read tables and prepare them for queries.': 'Leer tablas y prepararlas para consultas.',
  'Preparation limits': 'Límites de preparación',
  'Maximum items per preparation': 'Máximo de elementos por preparación',
  'Your maximum active preparations': 'Tu máximo de preparaciones activas',
  'Maximum preparation lifetime in minutes': 'Duración máxima de la preparación en minutos',
  'Preparation also expires when your session ends. These limits do not describe processing time or file size.':
    'La preparación también caduca cuando termina tu sesión. Estos límites no indican el tiempo de procesamiento ni el tamaño de los archivos.',
  'This is the interval between checks. Processing may take longer.':
    'Este es el intervalo entre comprobaciones. El procesamiento puede tardar más.',
  'The previous result is still being checked. Do not start another import.':
    'Se sigue comprobando el resultado anterior. No inicies otra importación.',
  'Local changes were preserved. Review this item before replacing it.':
    'Se han conservado los cambios locales. Revisa este elemento antes de reemplazarlo.',
  'Processing failed. Retry eligible items when available.':
    'El procesamiento ha fallado. Reintenta los elementos aptos cuando esté disponible.',
  'No tables were recognized. Check headers and table layout; Excel needs at least two populated header cells.':
    'No se han reconocido tablas. Revisa los encabezados y la disposición de los datos; en Excel se necesitan al menos dos celdas de encabezado con contenido.',
  'This item needs review before replacement.':
    'Es necesario revisar este elemento antes de reemplazarlo.',
  'This item needs attention. Check its status before retrying.':
    'Este elemento requiere atención. Comprueba su estado antes de reintentarlo.',
  'This file format is not supported.': 'Este formato de archivo no es compatible.',
  'This file format is not included in the accepted rules.':
    'Este formato de archivo no está incluido en las reglas aceptadas.',
  'Processing is not available for this file format.':
    'El procesamiento no está disponible para este formato de archivo.',
  'Access to this source file could not be verified.':
    'No se ha podido verificar el acceso a este archivo de origen.',
  'This file name cannot be imported.': 'No se puede importar este nombre de archivo.',
  'The folder structure is flattened by the accepted rules.':
    'Las reglas aceptadas agrupan los archivos en una sola carpeta.',
  'Review table correspondence before replacing this dataset.':
    'Revisa la correspondencia de las tablas antes de reemplazar este conjunto de datos.',
  'Waiting for processing information. Check the result again.':
    'Esperando información del procesamiento. Vuelve a comprobar el resultado.',
  'This item could not be imported. Check its status before retrying.':
    'No se ha podido importar este elemento. Comprueba su estado antes de reintentarlo.',
  'Exclusions follow the prepared selection.':
    'Se conservan las exclusiones de la selección preparada.',
  'Source and destination names are refreshed in the review.':
    'Los nombres de origen y destino se actualizan en la revisión.',
  'Prepare again': 'Preparar de nuevo',
  'Abandon the current preparation before preparing another selection.':
    'Abandona la preparación actual antes de preparar otra selección.',
  Cancelled: 'Cancelado',
  Failed: 'Fallido',
  Completed: 'Completado',
  Running: 'En ejecución',
  Queued: 'En cola',
  Retired: 'Retirado',
  Skipped: 'Omitido',
  Searchable: 'Disponible para búsqueda',
  'Last published': 'Última publicación',
  'Published file version': 'Versión publicada del archivo',
  'Published version available in search': 'Versión publicada disponible en las búsquedas',
  'Published version unavailable in search':
    'La versión publicada no está disponible en las búsquedas',
  Synchronized: 'Sincronizado',
  Processing: 'Procesando',
  Downloading: 'Descargando',
  Discovered: 'Detectado',
  'Completed with issues': 'Completado con incidencias',
  'Checking the result': 'Comprobando el resultado',
  'Local changes are preserved. Check the result before trying again.':
    'Los cambios locales se conservan. Comprueba el resultado antes de volver a intentarlo.',
  'Retry eligible items': 'Reintentar elementos aptos',
  'You can use files in answers once they are marked searchable.':
    'Solo podrás consultar los archivos cuando aparezcan como disponibles para búsquedas.',
  'The source check has not finished yet.': 'La revisión del origen aún no ha terminado.',
  'Stopping this run…': 'Deteniendo esta ejecución…',
  'Run details': 'Detalles de la ejecución',
  'View run': 'Ver ejecución',
  'Refresh runs': 'Actualizar ejecuciones',
  'Run history': 'Historial de ejecuciones',
  'Ask an administrator to review the retained item limit.':
    'Pide a un administrador que revise el límite de elementos conservados.',
  'Batch history is full. Ask an administrator to review the recorded batches.':
    'El historial de lotes está lleno. Pide a un administrador que revise los lotes registrados.',
  'Wait for active imports to finish before more files can be imported.':
    'Espera a que terminen las importaciones activas para poder importar más archivos.',
  'This import would exceed the storage limit. Ask an administrator to review storage capacity.':
    'Esta importación superaría el límite de almacenamiento. Pide a un administrador que revise la capacidad disponible.',
  'Retained files: {used} of {limit}.': 'Archivos conservados: {used} de {limit}.',
  'Batch history slots used: {used} of {limit}.':
    'Plazas ocupadas en el historial de lotes: {used} de {limit}.',
  'Active batches: {used} of {limit}.': 'Lotes activos: {used} de {limit}.',
  'Storage used: {used} of {limit} bytes.': 'Almacenamiento utilizado: {used} de {limit} bytes.',
  'Cancel this run? Completed copies stay in Koinon. No more items will be published by this run.':
    '¿Cancelar esta ejecución? Las copias completadas permanecerán en Koinon. Esta ejecución no publicará más elementos.',
  'Abandon preparation? This stops preparation and cancels its pending review. Accepted synchronization rules and original files stay unchanged.':
    '¿Abandonar la preparación? Se detendrá la preparación y se cancelará su revisión pendiente. Las reglas aceptadas y los archivos originales no cambiarán.',
  'Check that your connected account can still access the original source.':
    'Comprueba que tu cuenta conectada siga teniendo acceso al origen original.',
  'Choose a source folder your connected account can access.':
    'Elige una carpeta de origen a la que tenga acceso tu cuenta conectada.',
  'Source access could not be checked. Try again.':
    'No se ha podido comprobar el acceso al origen. Inténtalo de nuevo.',
  'This selection exceeds the preparation limit. Ask an administrator to review the limit.':
    'Esta selección supera el límite de preparación. Pide a un administrador que revise el límite.',
  'This folder exceeds the preparation limit. Choose a smaller subfolder.':
    'Esta carpeta supera el límite de preparación. Elige una subcarpeta más pequeña.',
  'Preparation needs to be checked. Check status before resuming.':
    'Es necesario comprobar la preparación. Comprueba el estado antes de reanudarla.',
  'Preparation capacity is full. Check your existing preparation before trying again.':
    'No hay capacidad disponible. Comprueba tu preparación actual antes de volver a intentarlo.',
  'Abandon preparation': 'Abandonar preparación',
  'Items on this page': 'Elementos en esta página',
  'Load checked items': 'Cargar elementos comprobados',
  'Checked items': 'Elementos comprobados',
  'Change destination': 'Cambiar destino',
  'Edit selection': 'Editar selección',
  'Check status': 'Comprobar estado',
  'Review prepared selection': 'Revisar selección preparada',
  'Resume preparation': 'Reanudar preparación',
  'Preparation expired': 'La preparación ha caducado',
  'Preparation abandoned': 'Preparación abandonada',
  'Cleaning preparation…': 'Limpiando la preparación…',
  'The selection changed. Prepare it again.': 'La selección ha cambiado. Prepárala de nuevo.',
  'Preparation needs attention': 'La preparación requiere atención',
  'Preparation complete': 'Preparación completa',
  'Checking for changes…': 'Comprobando cambios…',
  'Verifying selected content…': 'Verificando el contenido seleccionado…',
  'Finding selected content…': 'Buscando el contenido seleccionado…',
  'Synchronization approved. Start a sync when you are ready.':
    'Sincronización aprobada. Iníciala cuando quieras.',
  'Approve synchronization': 'Aprobar sincronización',
  'Connected sources': 'Fuentes conectadas',
  'Source accounts': 'Cuentas de origen',
  'Sources for answers': 'Fuentes para las respuestas',
  'Connected account': 'Cuenta conectada',
  'Account identity is unavailable.': 'La identidad de la cuenta no está disponible.',
  Connected: 'Conectada',
  'Reconnect required': 'Se requiere volver a conectar',
  Disconnected: 'Desconectada',
  'Waiting for account connection…': 'Esperando la conexión de la cuenta…',
  'Connect an account to import knowledge or verify your access to imported sources. Koinon does not change your original files.':
    'Conecta una cuenta para importar conocimiento o comprobar tu acceso a las fuentes importadas. Koinon no modifica tus archivos originales.',
  'Choose your accounts to verify access to imported knowledge. Local knowledge uses your Koinon permissions.':
    'Elige tus cuentas para comprobar el acceso al conocimiento importado. El conocimiento local utiliza tus permisos de Koinon.',
  'Use my saved source accounts': 'Usar mis cuentas de origen guardadas',
  'Choose accounts for this request': 'Elegir cuentas para esta solicitud',
  'Use local knowledge only': 'Usar solo conocimiento local',
  'Saved source accounts': 'Cuentas de origen guardadas',
  'Source accounts selected': 'Cuentas de origen seleccionadas',
  'Local knowledge only': 'Solo conocimiento local',
  'No source accounts saved. Imported knowledge will not be used.':
    'No hay cuentas de origen guardadas. No se utilizará conocimiento importado.',
  'Save as my default': 'Guardar como preferencia predeterminada',
  'Source account preference saved.': 'Preferencia de cuentas de origen guardada.',
  'Your source account preference changed elsewhere. Reload it before saving.':
    'Tu preferencia de cuentas de origen ha cambiado en otra sesión. Vuelve a cargarla antes de guardar.',
  'Reload preference': 'Volver a cargar la preferencia',
  'Could not load your source account preference. Try again.':
    'No se ha podido cargar tu preferencia de cuentas de origen. Inténtalo de nuevo.',
  'Check your current source account preference before saving again.':
    'Comprueba tu preferencia actual de cuentas de origen antes de volver a guardar.',
  Apply: 'Aplicar',
  'Loading accounts…': 'Cargando cuentas…',
  'Refresh accounts': 'Actualizar cuentas',
  'Loading more…': 'Cargando más…',
  'Continue browsing': 'Continuar explorando',
  'No matching items on this page.': 'No hay elementos coincidentes en esta página.',
  'No matching items.': 'No hay elementos coincidentes.',
  'Could not load accounts. Try again.': 'No se han podido cargar las cuentas. Inténtalo de nuevo.',
  'Access changed. Check your account and try again.':
    'El acceso ha cambiado. Comprueba tu cuenta e inténtalo de nuevo.',
  'Choose at most 100 source accounts.': 'Elige un máximo de 100 cuentas de origen.',
  'Choose one account for each provider and organization.':
    'Elige una cuenta por proveedor y organización.',
  'Selection needs to be checked again': 'Es necesario comprobar la selección de nuevo',
  'Disconnect account': 'Desconectar cuenta',
  'Disconnect this account?': '¿Desconectar esta cuenta?',
  'Synchronization using this account will stop. Imported knowledge will still require current source access. Original files will not change.':
    'La sincronización que utiliza esta cuenta se detendrá. El conocimiento importado seguirá requiriendo acceso vigente al origen. Los archivos originales no se modificarán.',
  'Keep connected': 'Mantener conectada',
  'Check the current account status before disconnecting again.':
    'Comprueba el estado actual de la cuenta antes de volver a desconectarla.',
  'Synchronization is not available in this installation.':
    'La sincronización no está disponible en esta instalación.',
  Synchronization: 'Sincronización',
  'Library actions': 'Acciones de la biblioteca',
  'New synchronization': 'Nueva sincronización',
  'Only when I start a sync': 'Solo cuando inicie una sincronización',
  'Review synchronization': 'Revisar sincronización',
  'Approve and start sync': 'Aprobar e iniciar sincronización',
  'Refresh review': 'Actualizar revisión',
  'Pause synchronization': 'Pausar sincronización',
  'Resume synchronization': 'Reanudar sincronización',
  'Cancel run': 'Cancelar ejecución',
  'Preview is partial. More items may be discovered.':
    'La vista previa es parcial. Es posible que se detecten más elementos.',
  'This preview has changed. Review the latest changes before starting.':
    'Esta vista previa ha cambiado. Revisa los últimos cambios antes de iniciar.',
  'This provider is not available in this organization.':
    'Este proveedor no está disponible en esta organización.',
  'Your browser blocked the sign-in window. Open sign-in to continue.':
    'Tu navegador ha bloqueado la ventana de inicio de sesión. Ábrela para continuar.',
  'Open sign-in': 'Abrir inicio de sesión',
  'Account connection was cancelled. No synchronization was created.':
    'Se ha cancelado la conexión de la cuenta. No se ha creado ninguna sincronización.',
  'Selection summary': 'Resumen de la selección',
  'Excluded folders and their contents will not be imported.':
    'Las carpetas excluidas y su contenido no se importarán.',
  'Remove exclusion': 'Quitar exclusión',
  'You cannot add knowledge here. Choose another destination.':
    'No puedes añadir conocimiento aquí. Elige otro destino.',
  'After downtime, missed updates run once when service resumes. When clocks move forward, the sync uses the next valid local time. When clocks move back, it runs once at the first occurrence.':
    'Tras una interrupción, las actualizaciones pendientes se ejecutan una vez al restablecerse el servicio. Si el reloj se adelanta, la sincronización usa la siguiente hora local válida. Si se atrasa, se ejecuta una vez en la primera ocurrencia.',
  'Source access is checked before imported knowledge is read, regardless of this choice.':
    'El acceso al origen se comprueba antes de leer el conocimiento importado, independientemente de esta opción.',
  'Future runs use these rules until you change them.':
    'Las próximas ejecuciones usarán estas reglas hasta que las cambies.',
  'Local changes were found. Koinon will keep them.':
    'Se han detectado cambios locales. Koinon los conservará.',
  'Ready for its first sync': 'Lista para la primera sincronización',
  'Synchronization paused': 'Sincronización pausada',
  'Checking the previous sync result…': 'Comprobando el resultado de la sincronización anterior…',
  'Sync completed': 'Sincronización completada',
  'Sync completed with items needing attention':
    'Sincronización completada con elementos que requieren atención',
  'Sync could not finish': 'No se ha podido completar la sincronización',
  'Sync cancelled. Completed imports remain available if access is still valid.':
    'Sincronización cancelada. Las importaciones completadas siguen disponibles si el acceso continúa vigente.',
  'Sync completed. No changes found.': 'Sincronización completada. No se han encontrado cambios.',
  'No files match these rules.': 'Ningún archivo coincide con estas reglas.',
  'No longer included in synchronization': 'Ya no está incluido en la sincronización',
  'Pause synchronization? New work will not start. Work already accepted may finish. Source permissions still apply.':
    '¿Pausar la sincronización? No se iniciará trabajo nuevo. El trabajo ya aceptado puede finalizar. Los permisos del origen siguen aplicándose.',
  'Cancel this run? Completed imports will be kept. The schedule will stay unchanged.':
    '¿Cancelar esta ejecución? Las importaciones completadas se conservarán. La programación no cambiará.',
  'Retire synchronization? It will stop updating Koinon, and its imported copies will become unavailable. Internal history and audit records will be retained. Original files will not change.':
    '¿Retirar la sincronización? Dejará de actualizar Koinon y sus copias importadas dejarán de estar disponibles. Se conservarán el historial interno y los registros de auditoría. Los archivos originales no se modificarán.',
  'Some source access could not be verified. Check your connected accounts and try again.':
    'No se ha podido comprobar el acceso a algunas fuentes. Comprueba tus cuentas conectadas e inténtalo de nuevo.',
  'This list has changed. Load the latest items.':
    'Esta lista ha cambiado. Carga los elementos más recientes.',
  'This synchronization changed elsewhere. Reload its current settings before continuing.':
    'Esta sincronización ha cambiado en otra sesión. Vuelve a cargar su configuración actual antes de continuar.',
  'Connect account': 'Conectar cuenta',
  'The connection timed out. Choose Connect account to sign in again.':
    'Se agotó el tiempo de espera de la conexión. Elige Conectar cuenta para volver a iniciar sesión.',
  'Account connected.': 'Cuenta conectada.',
  'Could not load source availability. Try again.':
    'No se ha podido cargar la disponibilidad de las fuentes. Inténtalo de nuevo.',
  'Account connection could not be started. Try again.':
    'No se ha podido iniciar la conexión de la cuenta. Inténtalo de nuevo.',
  'Account connection could not be completed. Try again.':
    'No se ha podido completar la conexión de la cuenta. Inténtalo de nuevo.',
  'Account sign-in is not configured for this browser. Contact your administrator.':
    'El inicio de sesión de la cuenta no está configurado para este navegador. Contacta con tu administrador.',
  'Account connection expired. Try again.':
    'La conexión de la cuenta ha caducado. Inténtalo de nuevo.',
  'Account connection could not be verified. Try again.':
    'No se ha podido verificar la conexión de la cuenta. Inténtalo de nuevo.',
  'Imports update Koinon. Your original files stay unchanged.':
    'Las importaciones actualizan Koinon. Tus archivos originales no se modifican.',
  'Find a SharePoint site': 'Buscar un sitio de SharePoint',
  'Source folders': 'Carpetas de origen',
  'Choose another drive': 'Elegir otra unidad',
  'Use this folder': 'Usar esta carpeta',
  'Source folder selected': 'Carpeta de origen seleccionada',
  'Selected source': 'Origen seleccionado',
  Exclude: 'Excluir',
  'Loading folders…': 'Cargando carpetas…',
  'Could not load folders. Try again.': 'No se han podido cargar las carpetas. Inténtalo de nuevo.',
  'Choose a source and at least one supported file format.':
    'Elige un origen y al menos un formato de archivo compatible.',
  'Choose a writable destination folder.':
    'Elige una carpeta de destino en la que puedas añadir conocimiento.',
  'Choose an interval within the supported limits.':
    'Elige un intervalo dentro de los límites admitidos.',
  'Choose a valid local time.': 'Elige una hora local válida.',
  'Choose a valid IANA timezone.': 'Elige una zona horaria IANA válida.',
  'Choose at least one weekday.': 'Elige al menos un día de la semana.',
  'Folder created. Select it to confirm your destination.':
    'Carpeta creada. Selecciónala para confirmar el destino.',
  'The folder could not be created. Try again.':
    'No se ha podido crear la carpeta. Inténtalo de nuevo.',
  'Accepted rules': 'Reglas aceptadas',
  'View synchronization': 'Ver sincronización',
  'Next sync': 'Próxima sincronización',
  'Synchronization steps': 'Pasos de sincronización',
  'Choose an account': 'Elegir una cuenta',
  'Selected destination': 'Destino seleccionado',
  'Folder name': 'Nombre de la carpeta',
  'The review checks the resulting paths and conflicts before you approve.':
    'La revisión comprueba las rutas resultantes y los conflictos antes de la aprobación.',
  'Interval in minutes': 'Intervalo en minutos',
  'Local time': 'Hora local',
  'IANA timezone': 'Zona horaria IANA',
  Weekdays: 'Días de la semana',
  'Items reviewed': 'Elementos revisados',
  'Check request': 'Comprobar solicitud',
  'Synchronization approved.': 'Sincronización aprobada.',
  'Synchronization request accepted.': 'Solicitud de sincronización aceptada.',
  'Could not load synchronizations. Try again.':
    'No se han podido cargar las sincronizaciones. Inténtalo de nuevo.',
  'The request outcome is not available. Check again before starting another operation.':
    'El resultado de la solicitud no está disponible. Compruébalo de nuevo antes de iniciar otra operación.',
  'The review result is unknown. Retry the same review request.':
    'El resultado de la revisión es desconocido. Reintenta la misma solicitud de revisión.',
  'Preparing review…': 'Preparando la revisión…',
  'Approving synchronization…': 'Aprobando la sincronización…',
  'Starting synchronization…': 'Iniciando la sincronización…',
  'Updating synchronization…': 'Actualizando la sincronización…',
  'Approval result is unknown. Check the request before starting a sync.':
    'El resultado de la aprobación es desconocido. Comprueba la solicitud antes de iniciar una sincronización.',
  'Sync start result is unknown. Check the request before trying again.':
    'El resultado del inicio es desconocido. Comprueba la solicitud antes de intentarlo de nuevo.',
  'Checking whether the request completed…': 'Comprobando si la solicitud ha finalizado…',
  'Source files resolve to the same destination path.':
    'Varios archivos de origen comparten la misma ruta de destino.',
  'An item already exists at this destination path.':
    'Ya existe un elemento en esta ruta de destino.',
  'Excluded items': 'Elementos excluidos',
  None: 'Ninguno',
  Yes: 'Sí',
  No: 'No',
  'Reconnect account': 'Volver a conectar la cuenta',
  'Continue with the same provider account to restore this connection.':
    'Continúa con la misma cuenta del proveedor para restablecer esta conexión.',
  'Continue to {provider} to choose your account and allow read access.':
    'Continúa en {provider} para elegir tu cuenta y permitir el acceso de lectura.',
  '{n} source accounts selected': '{n} cuentas de origen seleccionadas',
  'Choose content': 'Elegir contenido',
  'Keep folder structure': 'Conservar la estructura de carpetas',
  'Put files in one folder': 'Colocar los archivos en una carpeta',
  'Include subfolders': 'Incluir subcarpetas',
  'File formats': 'Formatos de archivo',
  'When a file leaves the selection': 'Cuando un archivo deja de estar incluido',
  'Size unknown': 'Tamaño desconocido',
  'Excluded files and folders': 'Archivos y carpetas excluidos',
  'Filter loaded items': 'Filtrar los elementos cargados',
  'Destination folder': 'Carpeta de destino',
  'Retire synchronization': 'Retirar sincronización',
  'Sync now': 'Sincronizar ahora',
  'Edit rules': 'Editar reglas',
  'Complete or cancel the table review before changing this synchronization.':
    'Completa o cancela la revisión de tablas antes de cambiar esta sincronización.',
  Breadcrumb: 'Ruta de navegación',
  'Resolve conflicts before approving this synchronization.':
    'Resuelve los conflictos antes de aprobar esta sincronización.',
  Create: 'Crear',
  Replace: 'Reemplazar',
  Move: 'Mover',
  Skip: 'Omitir',
  Conflict: 'Conflicto',
  Retire: 'Retirar',
  'Review expires': 'La revisión caduca',
  'Contact your administrator to enable a provider.':
    'Contacta con tu administrador para habilitar un proveedor.',
  'Only folders where you can add knowledge are selectable.':
    'Solo puedes seleccionar carpetas donde puedas añadir conocimiento.',
  'Create folder': 'Crear carpeta',
  'Loading…': 'Cargando…',
  'Source accounts are not available in this application.':
    'Las cuentas de origen no están disponibles en esta aplicación.',
  'Source synchronization is unavailable.': 'La sincronización de fuentes no está disponible.',
  'Known size': 'Tamaño conocido',
  'Items with unknown size': 'Elementos con tamaño desconocido',
  Content: 'Contenido',
  Structure: 'Estructura',
  Updates: 'Actualizaciones',
  Review: 'Revisión',
  'Import as': 'Importar como',
  Dataset: 'Conjunto de datos',
  'Every…': 'Cada…',
  Daily: 'Diariamente',
  Weekly: 'Semanalmente',
  'Retire its imported copy': 'Retirar su copia importada',
  'Pause for review': 'Pausar para revisar',
  Source: 'Origen',
  Destination: 'Destino',
  Schedule: 'Programación',
  Select: 'Seleccionar',
  'Open folder': 'Abrir carpeta',
  File: 'Archivo',
  Folder: 'Carpeta',
  minutes: 'minutos',
  Monday: 'Lunes',
  Tuesday: 'Martes',
  Wednesday: 'Miércoles',
  Thursday: 'Jueves',
  Friday: 'Viernes',
  Saturday: 'Sábado',
  Sunday: 'Domingo',
  create: 'Crear',
  replace: 'Reemplazar',
  move: 'Mover',
  skip: 'Omitir',
  conflict: 'Conflicto',
  retire: 'Retirar',
  active: 'Activa',
  paused: 'Pausada',
  retired: 'Retirada',
  reviewed: 'Revisada',
  reconnect_required: 'Se requiere volver a conectar',
  'Confirm synchronization change': 'Confirmar el cambio de sincronización',
};
