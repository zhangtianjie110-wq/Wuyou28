wuyoujnd28.com {
    encode gzip
    reverse_proxy 127.0.0.1:8787
    header -Server
}
