FROM node:24-alpine
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci
COPY frontend ./
EXPOSE 3020
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
