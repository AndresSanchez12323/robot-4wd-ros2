#pragma once

#include <math.h>
#include <stdint.h>

class ControlRumbo {
 public:
  void medir(uint32_t ahora, float ax, float ay, float az,
             float gx, float gy, float gz, bool detenido) {
    const uint32_t intervalo = ahora - ultimaMuestra;
    ultimaMuestra = ahora;
    if (detenido) {
      const float gravedad = sqrtf(ax * ax + ay * ay + az * az);
      if (gravedad >= 0.85f && gravedad <= 1.15f &&
          fabsf(gx) < 3.0f && fabsf(gy) < 3.0f && fabsf(gz) < 3.0f) {
        // La aceleración en reposo apunta hacia arriba, aunque el MPU esté inclinado.
        arribaX = ax / gravedad;
        arribaY = ay / gravedad;
        arribaZ = az / gravedad;
        const float reposo = gx * arribaX + gy * arribaY + gz * arribaZ;
        sesgo = referencia ? sesgo + 0.08f * (reposo - sesgo) : reposo;
        referencia = true;
      }
      return;
    }
    if (!activo || !referencia || intervalo == 0 || intervalo > 150) return;
    float medida = gx * arribaX + gy * arribaY + gz * arribaZ - sesgo;
    if (fabsf(medida) < 0.7f) medida = 0;
    velocidad += 0.45f * (medida - velocidad);
    // Limita la corrección acumulada cuando una rueda patina o encuentra resistencia.
    angulo = limitar(angulo + medida * (intervalo / 1000.0f), -20.0f, 20.0f);
  }

  void reiniciar() {
    activo = false;
    velocidad = 0;
    angulo = 0;
  }

  float desvio() const { return angulo; }
  float tasa() const { return velocidad; }

  void ajustar(const int (&orden)[4], int (&salida)[4], bool moviendo) {
    for (int i = 0; i < 4; ++i) salida[i] = orden[i];
    const int pwm = orden[0];
    if (!referencia || pwm < 60 || orden[1] != pwm || orden[2] != pwm || orden[3] != pwm) {
      reiniciar();
      return;
    }
    if (!moviendo) reiniciar();
    activo = true;
    const float limite = fminf(55.0f, 0.40f * pwm);
    // La prueba corta mejoró con 140/115. El MPU corrige por encima o por debajo de esa base.
    const float trimDerecha = pwm * (25.0f / 140.0f);
    const int correccion = static_cast<int>(roundf(limitar(
        trimDerecha + 4.0f * angulo + 1.4f * velocidad, -limite, limite)));
    // Giro hacia la izquierda: reduce la derecha. Giro hacia la derecha: reduce la izquierda.
    if (correccion > 0) salida[2] = salida[3] = pwm - correccion;
    if (correccion < 0) salida[0] = salida[1] = pwm + correccion;
  }

 private:
  static float limitar(float valor, float minimo, float maximo) {
    return fminf(maximo, fmaxf(minimo, valor));
  }

  uint32_t ultimaMuestra = 0;
  bool activo = false, referencia = false;
  float arribaX = 0, arribaY = 0, arribaZ = 0, sesgo = 0;
  float velocidad = 0, angulo = 0;
};
