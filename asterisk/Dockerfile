FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive TZ=America/Sao_Paulo
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      asterisk asterisk-modules asterisk-core-sounds-en asterisk-core-sounds-en-gsm \
      asterisk-moh-opsound-gsm tzdata ca-certificates curl iproute2 \
 && rm -rf /var/lib/apt/lists/*

COPY conf/ /opt/pabx-conf/
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh \
 && mkdir -p /etc/asterisk/pabx /var/spool/asterisk/monitor /var/lib/asterisk/sounds/pabx

EXPOSE 5060/udp 5060/tcp 8088/tcp 10000-20000/udp
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["asterisk", "-f", "-vvv"]
