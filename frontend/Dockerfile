FROM node:22-bullseye-slim

# Build-time proxy args (empty by default; set via `docker compose build --build-arg`),
# converted to ENV so pnpm / npm can reach the network through the proxy.
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ENV HTTP_PROXY=${HTTP_PROXY} \
    HTTPS_PROXY=${HTTPS_PROXY} \
    NO_PROXY=${NO_PROXY}

ENV PUPPETEER_SKIP_DOWNLOAD=true

# Set the working directory in the container
WORKDIR /app

# Install pnpm via the npmmirror registry (same version pin as package.json)
RUN npm install -g pnpm@10.32.1 --registry=https://registry.npmmirror.com

# Copy package manifest and lockfile first to cache deps in a docker layer
COPY package.json pnpm-lock.yaml /app/

# Install dependencies with pnpm against the npmmirror registry.
# Frozen lockfile keeps installs reproducible.
RUN pnpm install --frozen-lockfile --registry=https://registry.npmmirror.com

# Copy the current directory contents into the container at /app
COPY ./ /app/

# Expose port 5173 to access the server
EXPOSE 5173

# Command to run the application
CMD ["pnpm", "--registry=https://registry.npmmirror.com", "dev", "--host", "0.0.0.0"]
