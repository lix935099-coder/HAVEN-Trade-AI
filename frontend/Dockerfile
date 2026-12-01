FROM node:22-alpine
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
ENV NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
ENV HAVEN_BACKEND_ORIGIN=http://backend:8000
CMD ["npm","run","dev","--","--hostname","0.0.0.0"]
