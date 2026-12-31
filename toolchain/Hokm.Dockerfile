FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f
RUN npm install --global --ignore-scripts --no-audit --no-fund pnpm@10.32.1 \
    && test "$(pnpm --version)" = 10.32.1 && npm cache clean --force
ENV CI=1 HOME=/tmp
WORKDIR /cache
COPY package.json pnpm-lock.yaml ./
RUN echo '0d0ac4e38dc87131fb1350857fcd00c9f5a5f1bd125b712018391a36654f5dee  package.json' | sha256sum -c - \
    && echo 'ad6070d9055832869747bc4cdd70fa9aec443a1d09a56424590eba8631d39a5a  pnpm-lock.yaml' | sha256sum -c - \
    && pnpm install --frozen-lockfile --ignore-scripts --ignore-pnpmfile --store-dir /store \
    && rm -rf /cache/node_modules
USER 1000:1000
WORKDIR /tmp
