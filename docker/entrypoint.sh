#!/bin/bash
# Standard-Pterodactyl-Entrypoint: {{VAR}} im Startbefehl ersetzen und ausfuehren.
cd /home/container || exit 1
MODIFIED_STARTUP=$(echo -e "${STARTUP}" | sed -e 's/{{/${/g' -e 's/}}/}/g')
echo "container@pterodactyl~ ${MODIFIED_STARTUP}"
exec /bin/bash -c "${MODIFIED_STARTUP}"
